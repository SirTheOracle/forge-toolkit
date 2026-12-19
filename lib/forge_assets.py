"""Closed orchestrator asset inventory and provider routes, shared by install/bridge."""
from __future__ import annotations

import argparse
import importlib.util
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

TREE = Path(__file__).resolve().parent.parent
INCLUDE = re.compile(r"<<<INCLUDE\s+(\S+)\s*>>>")
TOKEN = re.compile(r"[A-Za-z0-9_-]+\Z")
WORKERS = ("claude-opus", "claude-sonnet", "codex-a", "codex-b")


def capability_lane(stage, worker, rollout, *, tree=TREE):
    cfg = json.loads((tree / "config/codex-forge-runtime.json").read_text())
    if rollout not in cfg["rollouts"]:
        raise ValueError("rollout-unknown")
    if stage not in cfg["stage_capabilities"]:
        raise ValueError("capability-unknown")
    cap = cfg["stage_capabilities"][stage]
    allowed = cfg["contain_codex_capabilities"]
    if worker.startswith("codex"):
        if rollout == "enforce":
            allowed = cfg["enforce_codex_capabilities"]
        elif rollout == "publish-enabled":
            allowed = cfg["publish_codex_capabilities"]
        lane = "codex" if cap in allowed else "reviewed-host"
        if cap not in cfg["contain_codex_capabilities"] and not cfg["codex"].get("private_codex_home_default", False):
            lane = "reviewed-host"
    else:
        lane = "claude" if cap in allowed else "reviewed-host"
    return {"capability_class": cap, "lane": lane, "rollout": rollout}


def latest_qa(root, slug):
    import yaml
    if not slug or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", slug):
        raise ValueError("verify requires a valid --slug")
    path = Path(root) / ".dev/proposals" / slug / "forge-log.yml"
    try:
        doc = yaml.safe_load(regular(path).read_text())
    except yaml.YAMLError as exc:
        raise ValueError("invalid QA history") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
        raise ValueError("invalid QA history")
    rows = []
    for entry in doc["entries"]:
        if not isinstance(entry, dict):
            raise ValueError("invalid QA history entry")
        if entry.get("stage") in ("qa", "qa-retry"):
            if not entry.get("timestamp"):
                raise ValueError("QA history has no timestamp")
            try:
                stamp = datetime.fromisoformat(str(entry["timestamp"]).replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("invalid QA timestamp") from exc
            if stamp.tzinfo is None:
                raise ValueError("QA timestamp has no timezone")
            rows.append((stamp.astimezone(timezone.utc), entry))
    if not rows:
        raise ValueError("verify requires prior QA history")
    rows.sort(key=lambda row: row[0])
    if len(rows) > 1 and rows[-1][0] == rows[-2][0]:
        raise ValueError("ambiguous latest QA history")
    row = rows[-1][1]
    if not row.get("response"):
        raise ValueError("latest QA is still pending")
    if not isinstance(row.get("to"), str):
        raise ValueError("latest QA worker is unknown")
    worker = {"opus": "claude-opus", "sonnet": "claude-sonnet", "codex": "codex-a",
              "orchestrator": "claude"}.get(row.get("to"), row.get("to"))
    if worker not in (*WORKERS, "claude"):
        raise ValueError("latest QA worker is unknown")
    return worker


def source_prompt_stage(stage, *, tree=TREE):
    """A stage with a capability class but no template: dispatched only with --source-prompt."""
    cfg = json.loads((tree / "config/codex-forge-runtime.json").read_text())
    return stage not in manifest(tree)["stages"] and stage in cfg["stage_capabilities"]


def select_source_prompt_route(stage, *, tree, rollout, worker, assigned, unavailable, absent):
    """Ad-hoc work has no tier or skill contract; the operator names the worker."""
    requested = worker or assigned
    if not requested:
        raise ValueError("stage has no default route; name a worker with --worker: " + stage)
    lane = capability_lane(stage, requested, rollout, tree=tree)
    result = {"stage": stage, "tier": None, "contract": "source-prompt", "requested_worker": requested,
              "selected_worker": None, "eligible_workers": [], "rejected_workers": {}, "rollout": rollout}
    if requested in absent:
        return dict(result, status="refused", reason="worker-absent", rejected_workers={requested: "worker-absent"})
    if requested.startswith("codex") and lane["lane"] == "reviewed-host":
        return dict(result, status="refused", reason="reviewed-host-required",
                    rejected_workers={requested: "reviewed-host-required"})
    result["eligible_workers"] = [requested]
    if requested in unavailable:
        return dict(result, status="wait", reason="assigned-worker-unavailable" if assigned else "requested-worker-unavailable")
    return dict(result, status="selected", selected_worker=requested,
                reason="assigned" if assigned else "explicit", **lane)


def select_route(stage, *, tree=TREE, rollout="contain", worker=None, assigned=None,
                 unavailable=(), absent=(), qa_worker=None, decision=None, record=False):
    """Gather one decision, then return its record or project it to the stable CLI schema."""
    named = worker if worker != "auto" else None
    if any(w not in WORKERS for w in (*absent, *unavailable, *(w for w in (named, assigned) if w))):
        raise ValueError("unknown worker")
    if named and assigned and named != assigned:
        raise ValueError("assigned worker cannot be substituted")
    if not record and source_prompt_stage(stage, tree=tree):
        return select_source_prompt_route(stage, tree=tree, rollout=rollout, worker=named,
                                          assigned=assigned, unavailable=unavailable, absent=absent)

    options = dict(root=tree, slug=None, session=None, handoff=None, superseding=(),
                   pipeline=None, size=None, author_wait_expired=False) | (decision or {})
    result = decision_route(stage, tree=tree, rollout=rollout, worker=worker, assigned=assigned,
                            unavailable=unavailable, absent=absent, qa_worker=qa_worker, **options)
    if record:
        return result
    return selection_output(result, tree=tree, rollout=rollout, named=assigned or named)


def selection_output(decision, *, tree, rollout, named):
    """Keep the public field names and exit statuses independent of record formatting."""
    stage = decision["stage"]
    status = decision["status"]
    selected = decision["selected"]
    reason = decision["reason"]
    if stage == "proposal":
        if named:
            raise ValueError("proposal is local, not worker-dispatched")
        return {"stage": stage, "status": status, "selected_worker": None,
                "requested_worker": None, "reason": reason,
                "required": ["native-children", "isolated-proposal", "local-log-close", "digest"]}
    policy = decision["replay"]["policy"]
    tier = policy["stages"][stage]["tier"]
    present = set(decision["replay"]["roster"])
    order = policy["tie_order"][tier]
    requested = named or next((w for w in order if w in present), None)
    rejected = decision["restricted"] | decision["excluded"]
    rejected.update({w: "worker-absent" for w in WORKERS if w not in present})
    result = {"stage": stage, "tier": tier, "requested_worker": requested, "selected_worker": selected,
              "eligible_workers": [w for w in order if w in decision["eligible"] and w in present],
              "rejected_workers": rejected, "rollout": rollout, "status": status, "reason": reason}
    if status == "local-prerequisites":
        result["required"] = ["native-children", "native-live-qa", "infra-lock", "local-log-close", "digest"]
    if selected:
        result.update(capability_lane(stage, selected, rollout, tree=tree))
        if not named and reason in ("sole-eligible", "rank:tie"):
            result["reason"] = ("default" if selected == requested
                                else rejected.get(requested, "default-worker-unavailable"))
    return result


def manifest(tree=TREE):
    return json.loads((tree / "config/orchestrator-assets.json").read_text())


def regular(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError(f"symlinked asset: {path}")
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"missing or non-regular asset: {path}")
    return path


def template(path, prompts, spec):
    text = regular(path).read_text()
    for name in INCLUDE.findall(text):
        if not TOKEN.fullmatch(name):
            raise ValueError(f"unsafe include: {name}")
        if name in spec["synthetic"]:
            if (prompts / (name + ".txt")).exists():
                raise ValueError(f"shadowed synthetic include: {name}")
            continue
        included = regular(prompts / (name + ".txt")).read_text()
        if INCLUDE.search(included):
            raise ValueError(f"nested include unsupported: {name}")
    return text


def source_inventory(tree, directories):
    tree = Path(tree).resolve()
    git = shutil.which("git")
    top = (subprocess.run([git, "-C", str(tree), "rev-parse", "--show-toplevel"],
                          capture_output=True) if git else None)
    if top and top.returncode == 0 and Path(os.fsdecode(top.stdout.rstrip(b"\n"))).resolve() == tree:
        listed = subprocess.check_output([git, "-C", str(tree), "ls-files", "-z", "--cached",
                                          "--others", "--exclude-standard", "--", *directories])
        return {os.fsdecode(name) for name in listed.split(b"\0") if name}
    return {str(path.relative_to(tree)) for base in directories for path in (tree / base).rglob("*")
            if (path.is_file() or path.is_symlink()) and "__pycache__" not in path.parts
            and path.name != ".DS_Store"}


def inventory(tree=TREE):
    spec = manifest(tree)
    errors = []
    closure = json.loads((tree / "config/orchestrator-files.json").read_text())
    expected = set(closure["files"])
    actual = source_inventory(tree, closure["directories"])
    errors += ["undeclared source asset: " + name for name in sorted(actual - expected)]
    for name in sorted(expected):
        try:
            regular(tree / name)
        except ValueError as exc:
            errors.append(str(exc))
    required = list(spec["required"])
    for provider, names in spec["providers"].items():
        base = "skills" if provider == "claude" else "codex-skills"
        required += [f"{base}/{name}/SKILL.md" for name in names]
        for path in sorted((tree / base).iterdir()):
            if path.is_dir() and path.name not in names:
                errors.append(f"undeclared provider skill: {base}/{path.name}")
    required += [f"digests/{stage}.txt" for stage in spec["stages"]]
    required += [f"prompts/{stage}.txt" for stage in spec["stages"]]
    for name in sorted(set(required)):
        try:
            regular(tree / name)
        except ValueError as exc:
            errors.append(str(exc))
    for path in sorted((tree / "digests").glob("*.txt")):
        if path.stem not in spec["stages"]:
            errors.append(f"undeclared digest: {path.name}")
    for base in ("prompts", "digests"):
        for path in sorted((tree / base).glob("*.txt")):
            try:
                if path.stem in spec["synthetic"] + spec["quarantined"]:
                    raise ValueError(f"forbidden tracked template: {path}")
                template(path, tree / "prompts", spec)
            except ValueError as exc:
                errors.append(str(exc))
    for stage, route in spec["stages"].items():
        if "strict_provider_order" in route and not isinstance(route["strict_provider_order"], bool):
            errors.append(f"invalid strict_provider_order: {stage}")
        for provider in route["providers"]:
            if route["skill"] and route["skill"] not in spec["providers"][provider]:
                errors.append(f"undeclared worker skill: {stage}/{provider}/{route['skill']}")
    return errors


class AbsentWorker(ValueError):
    pass


def route(stage, worker, *, tree=TREE, prompts=None, digests=None, skill_root=None, absent=(),
          admission_only=False, admission_mode="explicit"):
    spec = manifest(tree)
    if not TOKEN.fullmatch(stage):
        raise ValueError("invalid stage token")
    if stage not in spec["stages"]:
        raise ValueError(f"stage has no advertised asset contract: {stage}")
    provider = "codex" if worker.startswith("codex") else "claude" if worker.startswith("claude") else None
    entry = spec["stages"][stage]
    if any(w not in WORKERS for w in absent):
        raise ValueError("unknown worker")
    if worker in absent:
        raise AbsentWorker(worker)
    routing_files = (tree / "config/forge-routing.json", TREE / "lib/forge_routing.py")
    if worker in WORKERS and stage != "proposal" and all(path.is_file() for path in routing_files):
        policy, runtime, _ = routing_config(tree)
        mode = "auto" if admission_mode == "auto" else "explicit"
        roster = [candidate for candidate in WORKERS if candidate not in absent]
        denied, _ = routing_logic().structural(
            stage, policy=policy, runtime=runtime, assets=spec,
            rollout=os.environ.get("FORGE_CODEX_ROLLOUT", "contain"), roster=roster,
            mode=mode, history={})
        if worker in denied:
            raise ValueError(f"unsupported worker route: {stage}/{worker}")
    else:
        # Partial observe upgrades keep the bridge's legacy tier guard. Check the
        # installed manifest here without introducing a second stage-to-tier map.
        if provider not in entry["providers"]:
            raise ValueError(f"unsupported worker route: {stage}/{worker}")
    if admission_only:
        return ""
    prompts = Path(prompts or tree / "prompts")
    digests = Path(digests or tree / "digests")
    template(prompts / (stage + ".txt"), prompts, spec)
    template(digests / (stage + ".txt"), prompts, spec)
    skill = ""
    if entry["skill"]:
        root = Path(skill_root) if skill_root else Path.home() / (".codex" if provider == "codex" else ".claude") / "skills"
        skill = str(regular(root / entry["skill"] / "SKILL.md"))
    return skill


def snapshot_findings(root, slug, stage):
    if not slug or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", slug):
        raise ValueError("invalid slug")
    name = {"qa-retry": "issues.md", "fix-qa-retry": "fix-issues.md"}.get(stage)
    if name is None:
        raise ValueError("not a QA retry stage")
    source = regular(Path(root) / ".dev/qa" / slug / name)
    data = source.read_bytes()
    if not data.strip():
        raise ValueError("prior findings are empty")
    target = source.with_name("prior-" + name)
    if target.exists() or target.is_symlink():
        regular(target)
    fd, temporary = tempfile.mkstemp(prefix=".prior-", dir=source.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return str(target)


def routing_logic():
    path = TREE / "lib/forge_routing.py"
    spec = importlib.util.spec_from_file_location("forge_routing", path)
    if spec is None or spec.loader is None:
        raise ValueError("ROUTING_POLICY_MISSING")
    module = importlib.util.module_from_spec(spec)
    try:
        exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    except FileNotFoundError as exc:
        raise ValueError("ROUTING_POLICY_MISSING") from exc
    return module


def routing_config(tree):
    try:
        policy = json.loads((tree / "config/forge-routing.json").read_text())
    except FileNotFoundError as exc:
        raise ValueError("ROUTING_POLICY_MISSING") from exc
    if policy.get("schema") != "forge-routing/1":
        raise ValueError("ROUTING_POLICY_MISSING: invalid schema")
    return policy, json.loads((tree / "config/codex-forge-runtime.json").read_text()), manifest(tree)


def routing_yaml(path, fallback=None):
    import yaml
    try:
        source = path.read_text()
    except FileNotFoundError:
        return {}
    try:
        parsed = yaml.safe_load(source)
    except yaml.YAMLError:
        if fallback is None:
            return {}
        try:
            parsed = yaml.safe_load(fallback(source))
        except yaml.YAMLError:
            return {}
    return parsed if isinstance(parsed, dict) else {}


def forge_log_rows(path):
    def legacy_files(source):
        return re.sub(r"(?m)^([ \t]*files:)-([ \t])", r"\1\n      -\2", source)
    entries = routing_yaml(path, legacy_files).get("entries")
    return [row for row in entries if isinstance(row, dict)] if isinstance(entries, list) else []


def routing_command(arguments, *, timeout=4):
    try:
        result = subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def worker_routing_inputs(root, tree, session, roster, explicit_busy, all_rows):
    observations = {worker: {"pending": [], "busy": worker in explicit_busy} for worker in WORKERS}
    if not session:
        return observations, None
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", session):
        raise ValueError("invalid route session")
    tmux = os.environ.get("FORGE_TMUX_BIN", "tmux")
    incarnation = routing_command([tmux, "display-message", "-p", "-t", session + ":0.0", "#{session_created}"])
    if incarnation is None:
        return observations, None
    usage = routing_yaml(root / ".dev" / f"forge-usage.{session}.yml").get("workers") or {}
    # Read the activity generation only. Headroom and readiness always come from the usage ledger.
    activity = routing_yaml(root / ".dev" / f"forge-hygiene.{session}.{incarnation}.yml").get("workers") or {}
    for row in all_rows:
        worker = row.get("to")
        if worker not in observations or row.get("session") != session or row.get("response"):
            continue
        if str(row.get("incarnation")) == incarnation:
            values = [str(row[key]) for key in ("delivery_id", "timestamp") if row.get(key)]
            if values:
                observations[worker]["pending"].append(values)
    for index, worker in enumerate(WORKERS, 1):
        if worker not in roster:
            continue
        family = worker.split("-", 1)[0].upper()
        pane = routing_command([tmux, "display-message", "-p", "-t", f"{session}:0.{index}", "#{pane_id}"])
        observation = observations[worker]
        observation.update(pane=pane, incarnation=incarnation,
                           generation=(activity.get(worker) or {}).get("latest_generation"),
                           reading=usage.get(worker),
                           minimum=route_threshold("FORGE_WORKER_MIN_HEADROOM", family, 75),
                           alert=route_threshold("FORGE_CONTEXT_ALERT_HEADROOM", family, 25))
        broker = tree / "bin/forge-broker"
        query = json.dumps({"action": "active-delivery", "session": session, "pane": str(index)})
        try:
            result = subprocess.run([broker, "control", "--root", root], input=query, text=True,
                                    capture_output=True, timeout=3, check=False)
            delivery = json.loads(result.stdout) if result.returncode == 0 else {}
        except (OSError, ValueError, subprocess.TimeoutExpired):
            delivery = {}
        if delivery.get("state") == "open" and str(delivery.get("session_incarnation")) == incarnation:
            delivery_id = delivery.get("delivery_id")
            if delivery_id and not any(delivery_id in row for row in observation["pending"]):
                observation["pending"].append([delivery_id])
        if not observation["pending"] and pane is not None:
            health = routing_command([tree / "bin/forge-bridge", "pane-state", "--session", session,
                                      "--pane", str(index), "--kind", worker])
            observation["busy"] |= health in ("busy", "prompting")
    return observations, incarnation


def route_threshold(name, family, default):
    fallback = os.environ.get(name, str(default))
    candidate = os.environ.get(name + "_" + family) or fallback
    for value in (fallback, candidate):
        if not re.fullmatch(r"[0-9]{1,3}", value) or int(value) > 100:
            raise ValueError(f"CONFIG_ERROR: {name}({family}) must be an integer 0..100")
    return int(candidate)


def routing_factor(project, slug, stage, override):
    if override is not None:
        return override, "override"
    if not slug:
        return 1, "stage-default"
    if stage == "qa-fix-author":
        path = project / ".dev/qa" / slug / "issues.md"
        pattern = r"(?im)^[#* -]*(?:\*\*)?(?:MAJOR|CRITICAL)\b"
    elif stage in ("coding-author", "coding", "qa-fix", "fix-code-author", "fix-code"):
        path = project / ".dev/proposals" / slug / "implementation.md"
        pattern = r"(?im)^#{3,5}\s+Commit\s+\d+\b"
    else:
        return 1, "stage-default"
    try:
        count = len(re.findall(pattern, path.read_text()))
    except FileNotFoundError:
        return 1, "stage-default"
    return min(3, max(1, count)), "artifact"


def decision_route(stage, *, tree, rollout, worker, assigned, unavailable, absent,
                   root, slug, session, handoff, superseding, pipeline, size, author_wait_expired, qa_worker=None):
    logic = routing_logic()
    policy, runtime, assets = routing_config(tree)
    if stage not in policy["stages"] and stage != "proposal":
        raise ValueError("stage has no advertised asset contract: " + stage)
    root = root.resolve()
    if slug and not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", slug):
        raise ValueError("invalid route slug")
    if assigned and worker not in (None, "auto", assigned):
        raise ValueError("assigned worker cannot be substituted")
    roster = [w for w in WORKERS if w not in absent]
    slug_path = root / ".dev/proposals" / slug if slug else None
    rows = forge_log_rows(slug_path / "forge-log.yml") if slug_path else []
    all_rows = [row for path in (root / ".dev/proposals").glob("*/forge-log.yml") for row in forge_log_rows(path)]
    observations, incarnation = worker_routing_inputs(root, tree, session, roster, unavailable, all_rows)
    requested = assigned or (worker if worker != "auto" else None)
    mode = "handoff" if handoff else "assigned" if assigned else "explicit" if requested else "auto"
    handoff_worker = next((row.get("to") for row in rows if row.get("delivery_id") == handoff), None) if handoff else None
    if handoff and not handoff_worker:
        raise ValueError("handoff source delivery unknown")
    if not pipeline:
        pipeline = "fix-full" if stage.startswith("fix-") else "build"
    sequence = policy["pipelines"][pipeline]["stages"]
    done = [row["stage"] for row in rows if row.get("stage") and str(row.get("response", "")).startswith("FORGE_DONE")]
    cursor = [candidate for candidate in sequence[sequence.index(stage)+1:] if candidate not in done] if stage in sequence else []
    # Optional alternate planning modes and retry branches are not mandatory reservations.
    cursor = [candidate for candidate in cursor if candidate not in ("fix-plan-solo", "fix-investigate-solo")]
    dispatched = []
    route_dir = root / ".dev/forge-routing"
    for path in route_dir.glob("*/*.json"):
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if record.get("schema") != "forge-route-decision/1":
            continue
        for row in all_rows:
            route = row.get("route") or {}
            if (isinstance(route, dict) and route.get("decision_id") == record.get("decision_id")
                    and row.get("session") == session and str(row.get("incarnation")) == incarnation):
                dispatched.append({"worker": row.get("to"), "cost": record.get("cost", 0), "response": row.get("response")})
                break
    contributor_data = routing_yaml(slug_path / "contributors.yml") if slug_path else {}
    def latest_stage(stages):
        done_rows = [row for row in rows if row.get("stage") in stages
                     and str(row.get("response", "")).startswith("FORGE_DONE")]
        return max(done_rows, key=lambda row: row.get("timestamp") or "", default={})
    proposal = latest_stage(("proposal", "proposal-lite"))
    proposal_worker = proposal.get("to")
    proposal_provider = proposal_worker.split("-", 1)[0] if proposal_worker else None
    if (proposal.get("stage") == "proposal" and session and incarnation
            and proposal.get("session") == session and str(proposal.get("incarnation")) == incarnation):
        # The local-close alias is "claude" for both hosts. The qualified pane
        # records the producer provider separately from that pane-0 address.
        tmux = os.environ.get("FORGE_TMUX_BIN", "tmux")
        observed = routing_command([tmux, "display-message", "-p", "-t", session + ":0.0", "#{@forge-provider}"])
        if observed in ("claude", "codex"):
            proposal_provider = observed
    factor, factor_source = routing_factor(root, slug, stage, size)
    author_fallback = None
    author_tool = tree / "lib/forge_author.py"
    if stage == "coding-author" and slug and author_tool.is_file() and mode != "handoff":
        output = routing_command(["python3", author_tool, root, "state", slug, stage])
        if output is None:
            raise ValueError("AUTHOR_STATE_UNAVAILABLE")
        author_fallback = json.loads(output).get("reason") or None
    history = {
        "requested_worker": requested, "pipeline": pipeline, "task_factor": factor,
        "size_source": factor_source, "decision_id": uuid.uuid4().hex, "dispatched": dispatched,
        "proposal_provider": proposal_provider,
        "latest_qa": (qa_worker or latest_qa(root, slug)) if stage == "verify" else None,
        "handoff_from": handoff, "handoff_worker": handoff_worker,
        "prior_workers": {"implementation": latest_stage(("implementation",)).get("to"),
                          "fix-plan": latest_stage(("fix-plan", "fix-plan-revise", "fix-plan-solo")).get("to")},
        "contributors": contributor_data.get("workers", ()), "author_wait_expired": author_wait_expired,
        "author_fallback": author_fallback,
    }
    return logic.decide(stage, policy=policy, runtime=runtime, assets=assets, rollout=rollout, roster=roster,
                        mode=mode, observations=observations, history=history, cursor=cursor, now=time.time(),
                        superseding=superseding)


def route_table(tree):
    logic = routing_logic()
    policy, runtime, assets = routing_config(tree)
    rollout = runtime["default_rollout"]
    notes = {
        "fix-investigate": "Claude Agent Teams skill; Codex native-child port requires qualification",
        "fix-plan": "Claude Agent Teams skill; Codex native-child port requires qualification",
        "fix-plan-revise": "Claude Agent Teams skill; Codex native-child port requires qualification",
        "fix-reproduce": "Runs live reproduction and production observation",
        "fix-code-author": "Quick fix pins eligible Codex A; full fix uses ranking",
        "review": "Auto prefers the opposite proposal provider; named routes use provider order",
        "impl-review": "Auto excludes the implementation worker when a peer is eligible",
        "fix-plan-review": "Auto excludes the planner when a peer is eligible",
        "verify": "Always refuses the latest QA worker",
    }
    lines = [
        "<!-- forge-route-table:begin -->",
        f"Eligibility under the default `{rollout}` rollout, before roster and workload checks.",
        "",
        "| Stage | Tier | Eligible workers | Restrictions and conditions |",
        "| --- | --- | --- | --- |",
        "| `proposal` | Local | Pane 0 | Native isolated proposal workflow required |",
    ]
    for stage, spec in policy["stages"].items():
        result = logic.decide(stage, policy=policy, runtime=runtime, assets=assets, rollout=rollout,
                              roster=WORKERS, mode="auto", observations={}, history={"latest_qa": "claude"},
                              cursor=[], now=0)
        candidates = policy["tiers"][spec["tier"]]
        eligible = ", ".join(f"`{worker}`" for worker in candidates if worker in result["eligible"]) or "—"
        restricted = ", ".join(f"`{worker}` ({result['restricted'][worker]})"
                               for worker in candidates if worker in result["restricted"])
        note = notes.get(stage)
        if spec.get("independent_of") == "contributors":
            note = "Auto prefers a worker outside the tested tree’s contributor set"
        restrictions = ". ".join(part for part in (restricted, note) if part) or "—"
        lines.append(f"| `{stage}` | {spec['tier'].upper()} | {eligible} | {restrictions} |")
    lines.append("<!-- forge-route-table:end -->")
    return "\n".join(lines)


ROUTE_COUNTERS = ("forge_done", "attempts", "resets", "continuations", "low_headroom",
                  "unknown_readings", "mandatory", "interchangeable", "size_weighted_load")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("check", "route", "select", "lane", "contract", "snapshot-findings", "table"))
    parser.add_argument("--tree", type=Path, default=TREE)
    parser.add_argument("--stage")
    parser.add_argument("--worker")
    parser.add_argument("--assigned-worker")
    parser.add_argument("--admission-only", action="store_true")
    parser.add_argument("--unavailable", action="append", default=[])
    parser.add_argument("--absent", action="append", default=[])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--slug")
    parser.add_argument("--decide", action="store_true")
    parser.add_argument("--session")
    parser.add_argument("--handoff-from")
    parser.add_argument("--superseding", action="append", default=[])
    parser.add_argument("--pipeline", choices=("build", "fix-full", "fix-quick"))
    parser.add_argument("--size", type=int, choices=(1, 2, 3))
    parser.add_argument("--author-wait-expired", action="store_true")
    args = parser.parse_args()
    if args.action not in ("check", "table") and not args.stage:
        parser.error("--stage is required")
    if args.action == "route" and not args.worker:
        parser.error("--worker is required")
    try:
        if args.action == "table":
            print(route_table(args.tree))
            return 0
        if args.action == "check":
            errors = inventory(args.tree)
            print("\n".join(errors) if errors else "Asset inventory complete")
            return bool(errors)
        if args.action == "snapshot-findings":
            print(snapshot_findings(args.root.resolve(), args.slug, args.stage))
            return 0
        if args.action == "contract":
            print("source-prompt" if source_prompt_stage(args.stage, tree=args.tree) else "asset")
            return 0
        if args.action in ("select", "lane"):
            rollout = os.environ.get("FORGE_CODEX_ROLLOUT", "contain")
            if args.action == "lane":
                for key, value in capability_lane(args.stage, args.worker or "", rollout, tree=args.tree).items():
                    print(f"{key}={value}")
                return 0
            result = select_route(
                args.stage, tree=args.tree, rollout=rollout, worker=args.worker, assigned=args.assigned_worker,
                unavailable=args.unavailable, absent=args.absent, record=args.decide,
                decision={"root": args.root, "slug": args.slug, "session": args.session,
                          "handoff": args.handoff_from, "superseding": args.superseding,
                          "pipeline": args.pipeline, "size": args.size,
                          "author_wait_expired": args.author_wait_expired})
            print(json.dumps(result, sort_keys=True))
            return 0 if result["status"] == "selected" else 3
        provider = "codex" if args.worker.startswith("codex") else "claude"
        print(route(args.stage, args.worker, tree=args.tree,
                    prompts=os.environ.get("FORGE_PROMPTS_DIR"), digests=os.environ.get("FORGE_DIGESTS_DIR"),
                    skill_root=os.environ.get("FORGE_" + provider.upper() + "_SKILLS_DIR"), absent=args.absent,
                    admission_only=args.admission_only,
                    admission_mode=os.environ.get("FORGE_ROUTE_ASSET_MODE", "explicit")))
        return 0
    except AbsentWorker as exc:
        print(f"ASSET_REFUSED worker-absent {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(("ROUTE_REFUSED: " if args.action in ("select", "lane") else "ASSET_REQUIRED: ") + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
