"""Pure routing policy and replayable decisions for the Forge pipelines."""
from datetime import datetime
from hashlib import sha256
import json


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def capability_lane(stage, worker, rollout, runtime):
    if rollout not in runtime["rollouts"]:
        raise ValueError("rollout-unknown")
    if stage not in runtime["stage_capabilities"]:
        raise ValueError("capability-unknown")
    capability = runtime["stage_capabilities"][stage]
    contain = runtime["contain_codex_capabilities"]
    allowed = {
        "enforce": runtime["enforce_codex_capabilities"],
        "publish-enabled": runtime["publish_codex_capabilities"],
    }.get(rollout, contain)
    if not worker.startswith("codex-"):
        return "claude" if capability in contain else "reviewed-host"
    if capability in runtime.get("always_reviewed_host_capabilities", ()):
        return "reviewed-host"
    if capability not in contain and not runtime["codex"].get("private_codex_home_default"):
        return "reviewed-host"
    return "codex" if capability in allowed else "reviewed-host"


def structural(stage, *, policy, runtime, assets, rollout, roster, mode, history):
    spec = policy["stages"][stage]
    tier_workers = policy["tiers"][spec["tier"]]
    entry = assets["stages"][stage]
    providers = entry["providers"]
    requested_provider = None
    if entry.get("strict_provider_order") and mode in ("explicit", "assigned"):
        present_providers = {worker.split("-", 1)[0] for worker in roster if worker in tier_workers}
        requested_provider = next((provider for provider in providers if provider in present_providers), None)
    eligible = []
    restricted = {}
    for worker in (worker for tier in policy["tiers"].values() for worker in tier):
        provider = worker.split("-", 1)[0]
        if worker not in tier_workers:
            restricted[worker] = "reasoning-tier"
        elif provider not in providers:
            restricted[worker] = "worker-skill-unsupported"
        elif requested_provider and provider != requested_provider:
            restricted[worker] = "provider-order"
        elif provider == "codex" and capability_lane(stage, worker, rollout, runtime) != "codex":
            restricted[worker] = "reviewed-host-required"
        elif spec.get("independent_of") == "latest-qa-worker" and worker == history.get("latest_qa"):
            restricted[worker] = "latest-qa-worker"
        else:
            eligible.append(worker)
    return restricted, eligible


def read_time(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        result = datetime.fromisoformat(value)
        return result.timestamp() if result.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def readiness(observation, now, max_age):
    reading = observation.get("reading") or {}
    measured = read_time(reading.get("measured_at"))
    if not reading:
        return 2, "missing"
    if reading.get("confidence") != "high":
        return 2, "confidence"
    if measured is None or not 0 <= now - measured <= max_age:
        return 2, "age"
    for field in ("incarnation", "pane", "generation"):
        current = observation.get(field)
        actual = reading.get(field)
        if current is None or actual is None or str(actual) != str(current):
            return 2, field
    headroom = reading.get("headroom")
    if type(headroom) is not int or not 0 <= headroom <= 100:
        return 2, "headroom"
    if headroom <= observation.get("alert", 25):
        return 3, "low"
    if headroom <= observation.get("minimum", 75):
        return 1, "reset-due"
    return 0, "healthy"


def excluded_workers(stage, policy, candidates, history, *, surviving):
    rule = policy["stages"][stage].get("independent_of")
    if rule == "proposal-provider":
        provider = history.get("proposal_provider")
        barred = {w for w in candidates if w.split("-", 1)[0] == provider}
    elif rule == "contributors":
        barred = set(history.get("contributors", ()))
    else:
        known = history.get("prior_workers", {}).get(rule)
        barred = {known} if known and rule != "latest-qa-worker" else set()
    restricted = {w: "independence" for w in candidates if w in barred}
    if restricted and not set(surviving).difference(restricted):
        return {}, ["no-independent-qa-peer" if rule == "contributors" else "no-independent-peer"]
    return restricted, []


def decide(stage, *, policy, runtime, assets, rollout, roster, mode,
           observations, history, cursor, now, superseding=()):
    """Select a stage worker. Inputs are normalized, JSON-shaped observations."""
    if mode not in ("auto", "explicit", "assigned", "handoff", "blocked-continuation", "local-exception"):
        raise ValueError("routing-mode-unknown")
    if rollout not in runtime["rollouts"]:
        raise ValueError("rollout-unknown")
    request = history.get("requested_worker")
    workers = tuple(worker for tier in policy["tiers"].values() for worker in tier)
    if any(worker not in workers for worker in roster) or (request and request not in workers):
        raise ValueError("unknown worker")
    now = read_time(now)
    if now is None:
        raise ValueError("invalid route time")
    if stage != "proposal" and stage not in policy["stages"]:
        raise ValueError("stage has no advertised routing policy: " + stage)
    if stage == "verify" and not history.get("latest_qa"):
        raise ValueError("verify requires latest QA worker")

    reason = None
    selected = None
    status = "wait"
    waived = []
    restricted = {}
    excluded = {}
    eligible = []
    unavailable = {}
    ranking = []
    inputs = {}
    cost = 0
    key_form = None
    default = None
    dispatch_stage = stage
    size_source = history.get("size_source", "stage-default")
    task_factor = history.get("task_factor", 1)
    if type(task_factor) is not int or task_factor not in (1, 2, 3):
        raise ValueError("task factor must be 1, 2 or 3")

    if stage == "proposal":
        status = "refused" if request else "local-prerequisites"
        reason = "proposal-not-worker-dispatched" if request else "native-isolated-proposal-required"
    elif mode == "blocked-continuation":
        if request not in policy["tiers"][policy["stages"][stage]["tier"]]:
            raise ValueError("blocked continuation crosses reasoning tier")
        selected, status, reason = request, "selected", mode
    else:
        spec = policy["stages"][stage]
        tier = spec["tier"]
        restricted, eligible = structural(
            stage, policy=policy, runtime=runtime, assets=assets, rollout=rollout,
            roster=roster, mode=mode, history=history)
        automatic_restricted, auto_eligible = structural(
            stage, policy=policy, runtime=runtime, assets=assets, rollout=rollout,
            roster=roster, mode="auto", history=history)
        loads = dict.fromkeys(workers, 0)
        for row in history.get("dispatched", ()):
            worker = row.get("worker")
            if worker in loads and not str(row.get("response", "")).startswith("FORGE_SUPERSEDED"):
                loads[worker] += row["cost"]
        reserved = dict.fromkeys(workers, 0)
        all_workers = tuple(worker for values in policy["tiers"].values() for worker in values)
        for future in cursor:
            if future not in policy["stages"]:
                continue
            _, candidates = structural(future, policy=policy, runtime=runtime, assets=assets,
                                       rollout=rollout, roster=all_workers, mode="auto", history=history)
            barred, _ = excluded_workers(future, policy, candidates, history, surviving=candidates)
            remaining = [worker for worker in candidates if worker not in barred]
            if len(remaining) == 1:
                reserved[remaining[0]] += policy["stages"][future]["size"]

        for worker in workers:
            observation = observations.get(worker) or {}
            reading = observation.get("reading") or {}
            readiness_class, readiness_reason = readiness(observation, now, policy["reading_max_age_s"])
            inputs[worker] = {
                **{key: reading.get(key) for key in (
                    "headroom", "confidence", "measured_at", "incarnation", "pane", "generation", "source")},
                "readiness": readiness_class, "readiness_reason": readiness_reason,
                "load": loads[worker], "reserved": reserved[worker],
            }
            if worker not in roster:
                unavailable[worker] = "absent"
            elif any(not set(row if isinstance(row, list) else [row]).intersection(superseding)
                     for row in observation.get("pending", ())):
                unavailable[worker] = "busy:pending"
            elif not observation.get("pending") and observation.get("busy"):
                unavailable[worker] = "busy:observed"

        auto_excluded, auto_waived = excluded_workers(
            stage, policy, auto_eligible, history,
            surviving=[worker for worker in auto_eligible if worker not in unavailable])
        if mode in ("auto", "handoff"):
            excluded = auto_excluded.copy()
            waived = auto_waived
            if mode == "handoff" and history.get("handoff_worker") in eligible:
                source = history["handoff_worker"]
                peers = [worker for worker in eligible if worker != source]
                excluded, waived = excluded_workers(stage, policy, peers, history, surviving=peers)
                excluded[source] = "handoff-source"
        auto_available = [w for w in auto_eligible if w not in unavailable and w not in auto_excluded]
        eligible = [w for w in eligible if w not in excluded]
        ready = [w for w in eligible if w not in unavailable]
        cost = spec["size"] * task_factor
        large = cost >= policy["large_task_units"]
        # In a mixed throughput build the mandatory integrator and QA assignment
        # reserves Sonnet's capacity. Keep authoring with its eligible peer even when
        # the bridge must obtain fresh context at this new assignment boundary.
        reservation_first = tier == "throughput" and spec["role"] == "author" and any(
            reserved[w] for w in policy["tiers"][tier]
        )
        if reservation_first:
            key_form = "author-reservation-first"
        else:
            key_form = "readiness-first" if large else "load-first"

        def key(worker):
            headroom = inputs[worker]["readiness"]
            workload = loads[worker] + reserved[worker]
            tie = policy["tie_order"][tier].index(worker)
            if reservation_first:
                return reserved[worker], workload, headroom, tie
            return (headroom, workload, tie) if large else (workload, headroom, tie)
        ranking = [{"worker": w, "key": list(key(w))} for w in sorted(ready, key=key)]
        default = min(auto_available, key=key) if auto_available else None
        quick = stage == "fix-code-author" and history.get("pipeline") == "fix-quick"
        quick_eligible = quick and "codex-a" in roster and "codex-a" not in automatic_restricted
        if quick_eligible:
            default = "codex-a" if "codex-a" in auto_available else None

        author = spec["role"] == "author"
        peer = next(w for w in policy["tiers"][tier] if w.startswith("codex-"))
        integrator = next(w for w in policy["tiers"][tier] if w != peer)
        author_blocked = history.get("author_fallback") if author else None
        busy_peer = peer not in restricted and unavailable.get(peer, "").startswith("busy:")
        if mode == "auto" and author_blocked:
            if integrator in ready:
                selected, status, reason = integrator, "selected", author_blocked
            else:
                reason = author_blocked
            waived = [*waived, author_blocked]
        elif mode == "auto" and author and busy_peer:
            if history.get("author_wait_expired") and integrator in ready:
                selected, status, reason = integrator, "selected", "author-fallback:peer-busy-timeout"
            else:
                reason = "author-peer-busy"
        elif mode in ("explicit", "assigned"):
            if not request:
                raise ValueError("named route requires a worker")
            if author_blocked:
                status, reason = "refused", author_blocked
            elif unavailable.get(request) == "absent":
                status, reason = "refused", "worker-absent"
            elif request in restricted:
                status, reason = "refused", restricted[request]
            elif request in unavailable:
                # C10: a busy (not absent, not structurally restricted) named worker is
                # not "silently replaced" by another candidate and is not refused either
                # — status stays at its "wait" default so the caller holds the request
                # open for this exact worker. What must not happen (CRITICAL-4) is the
                # BRIDGE treating that "wait" as an immediate hard refusal that preempts
                # its own legacy gates (Hard Rule 22, infra-lock): see cmd_dispatch's
                # explicit/assigned deferral, which is the actual fix for that symptom.
                reason = "assigned-worker-unavailable" if mode == "assigned" else "requested-worker-unavailable"
            else:
                selected, status, reason = request, "selected", mode
        elif quick_eligible and mode == "auto":
            if "codex-a" in ready:
                selected, status, reason = "codex-a", "selected", "quick-author-pin"
            else:
                reason = "author-peer-busy"
        elif ranking:
            selected, status = ranking[0]["worker"], "selected"
            if mode == "handoff":
                reason = "handoff:" + history["handoff_from"]
            elif len(ranking) == 1:
                reason = "sole-eligible"
            else:
                first, second = ranking[0]["key"], ranking[1]["key"]
                labels = ("readiness", "load", "tie") if large else ("load", "readiness", "tie")
                if reservation_first:
                    labels = ("load", "load", "readiness", "tie")
                reason = "rank:" + next(label for label, a, b in zip(labels, first, second) if a != b)
        elif mode == "handoff":
            source = history.get("handoff_worker")
            if eligible:
                reason = "handoff-wait:" + eligible[0]
            elif source and source not in restricted and source in roster:
                selected, status, reason = source, "selected", "handoff-self:no-eligible-peer"
        elif stage in ("qa", "qa-retry") and unavailable.get("codex-b", "").startswith("busy:"):
            status, reason = "local-prerequisites", "no-eligible-throughput-worker"
        if selected and mode == "auto" and spec["role"] == "author" and not selected.startswith("codex-"):
            dispatch_stage = stage.removesuffix("-author")
            if not reason or not reason.startswith("author-fallback:"):
                reason = "author-collapse"
            peer = next(w for w in policy["tiers"][tier] if w != selected)
            if peer not in roster or peer in restricted:
                waived = [*waived, "no-eligible-author-peer"]

    replay = {
        "stage": stage, "policy": policy, "runtime": runtime, "assets": assets, "rollout": rollout,
        "roster": list(roster), "mode": mode, "observations": observations, "history": history,
        "cursor": list(cursor), "now": now, "superseding": list(superseding),
    }
    record = {
        "schema": "forge-route-decision/1", "stage": stage, "dispatch_stage": dispatch_stage,
        "mode": mode, "status": status, "inputs": inputs, "restricted": restricted, "excluded": excluded,
        "waived": waived, "unavailable": unavailable, "eligible": eligible, "cost": cost,
        "size_source": size_source, "key_form": key_form, "ranking": ranking, "selected": selected,
        "reason": reason or "no-eligible-worker-available", "default_would_be": default,
        "policy_sha256": sha256(canonical([policy, runtime, assets])).hexdigest(), "replay": replay,
    }
    # A redispatch is a distinct event even if its decision has identical inputs.
    record["decision_id"] = history.get("decision_id") or sha256(canonical(record)).hexdigest()[:32]
    return record
