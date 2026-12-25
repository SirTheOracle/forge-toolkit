#!/usr/bin/env python3
"""Disposable executable fixture. All state lives beside this script, never in user roots."""
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import yaml

BASE = Path(__file__).resolve().parent.parent
STATE = BASE / 'fixture-state.json'
args = sys.argv[1:]
name = Path(sys.argv[0]).name

def load():
    return json.loads(STATE.read_text())

def save(data):
    temporary = STATE.with_suffix('.tmp')
    temporary.write_text(json.dumps(data))
    temporary.replace(STATE)

def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace('+00:00', 'Z')

def value(flag, default=None):
    return args[args.index(flag)+1] if flag in args else default

def own_process():
    """This fixture call's own pid and `ps lstart` start stamp, mirroring the `process` field
    a real `lib/forge_end.py` writes (V2-1), so an e2e case can simulate a genuinely live or a
    genuinely dead End/Finish process rather than faking the collector's own liveness check."""
    pid = os.getpid()
    out = subprocess.run(['/bin/ps', '-o', 'lstart=', '-p', str(pid)], capture_output=True, text=True)
    return {'pid': pid, 'started': out.stdout.strip()}

def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))

# ── orchestrator-view records (shapes mirror bin/forge-cc-hook + bin/forge exactly) ──────────
def precise():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')

def capture_id():
    return 't' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:8]

def inc_key(s):
    import hashlib
    blob = '\x00'.join((os.path.realpath(s['root']), s['name'], s['id'], str(s['created'])))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]

def ident(s):
    return {'root': s['root'], 'session': s['name'], 'session_id': s['id'], 'session_created': str(s['created'])}

# ── cc-worker-live-activity multi-seat mode (opt-in via `worker-mode`; OFF by default, so every
# other spec sees today's fixture). Distinct pane ids per session; the worker cycle's own WIDE
# list-panes (with @forge-worker receipts) is answered here, discovery's 4-column one is not
# changed. Screens are REAL Step 0a captures (web/backend/tests/fixtures/worker_screens, copied to
# worker-screens/ by scripts/e2e-server.mjs), so the shipped classifier is what the spec exercises.
SEATS = ('claude', 'claude-opus', 'claude-sonnet', 'codex-a', 'codex-b')     # bin/forge-start receipts
WORKER_SCREENS = {
    'claude': {'busy': 'busy-2.1.346-1', 'idle': 'idle-2.1.346-1', 'bg': 'bg-2.1.346-1',
               'dialog_permission': 'dialog_permission-2.1.346-1', 'dialog_question': 'dialog_question-2.1.346-1',
               'unknown': 'clipped-2.1.346-1'},
    'codex': {'busy': 'busy-0.177.1-1', 'idle': 'idle-0.177.1-1', 'bg': 'bg-0.177.1-1',
              'unknown': 'clipped-0.177.1-1'},
}

def seat_pane(i, n):
    return '%%%d' % (100 + 10 * i + n)

def seat_pid(i, n):
    return 40000 + 100 * i + 10 * n

def seat_state(s, label):
    return s.setdefault('workers', {}).setdefault(label, {'screen': 'idle', 'bg': False, 'gone': False, 'exited': False})

def seat_rows(i, s):
    for n, label in enumerate(SEATS):
        if n and seat_state(s, label)['gone']:
            continue
        yield [s['id'], '@1', '0', str(n), seat_pane(i, n), str(seat_pid(i, n)), 'zsh', '0', '120', '40', label]

def worker_screen(state, target):
    for i, s in enumerate(state['sessions']):
        for n, label in enumerate(SEATS):
            if n and seat_pane(i, n) == target:
                provider = 'claude' if label.startswith('claude') else 'codex'
                name = WORKER_SCREENS[provider][seat_state(s, label)['screen']]
                return (BASE/'worker-screens'/provider/f'{name}.txt').read_text()
    return None

def ps_rows(state):
    start = time.strftime('%a %b %d %H:%M:%S %Y', time.localtime(time.time() - 60))
    rows = []
    for i, s in enumerate(state['sessions'] if state.get('workers_mode') else []):
        for n, label in enumerate(SEATS[1:], start=1):
            st = seat_state(s, label)
            if st['gone']:
                continue
            shell = seat_pid(i, n)
            rows.append((shell, 1, 'Ss', '-zsh'))
            if st['exited']:
                continue
            claude = label.startswith('claude')
            rows.append((shell + 1, shell, 'S', 'claude --model x' if claude else '/opt/bin/codex -C /x'))
            if st['bg']:        # Step 0a's shape: the tool shell is a session leader directly under the agent
                rows.append((shell + 2, shell + 1, 'Ss', '/bin/zsh -c source /h/.claude/shell-snapshots/snapshot-zsh-1.sh && sleep 999'
                             if claude else 'sleep 999'))
                rows.append((shell + 3, shell + 2, 'S', 'sleep 999'))
    return ['%d %d %s 0:00.00 %s %s' % (pid, ppid, start, stat, cmd) for pid, ppid, stat, cmd in rows]

def turn_write(s, cid, *, origin, tstate, dispatch_ids=(), owner=None, assistant=None, started=None, interim=None):
    dev = Path(s['root'])/'.dev'; now = precise()
    rec = {'schema': 'cc-orchestrator-turn/1', 'kind': 'orchestrator-turn', 'capture_id': cid,
           'turn_id': None, 'pane_index': 0, **ident(s), 'started_at': started or now,
           'completed_at': now if tstate == 'complete' else None, 'updated_at': now,
           'state': tstate, 'origin': origin, 'dispatch_ids': list(dispatch_ids),
           'owner_payload': None, 'assistant_payload': None, 'assistant_text_state': 'unavailable',
           'looks_like_question': False, 'question_snippet': None,
           # F-030: the real hook writes this on every unregistered deployment; the fixture must
           # match, not omit it.
           'provider': 'unknown', 'provider_observation': 'unknown',
           'association': 'proved' if tstate == 'complete' else None, 'overlap': False}
    for side, text in (('owner', owner), ('assistant', assistant)):
        if text is not None:
            rel = f'.dev/attention/payloads/turn.{cid}.{side}.txt'
            (Path(s['root'])/rel).parent.mkdir(parents=True, exist_ok=True)
            (Path(s['root'])/rel).write_text(text)
            rec.update({f'{side}_payload': rel, f'{side}_text_state': 'full', f'{side}_bytes': len(text.encode())})
    if interim:
        rec['interim'] = interim
    if assistant is not None and assistant.rstrip().endswith('?'):
        rec.update(looks_like_question=True, question_snippet=assistant[-200:])
    write(dev/'attention'/'turns'/f'turn.{cid}.json', rec)
    write(dev/'attention'/'turns'/f'current.{inc_key(s)}.json',
          {'schema': 'cc-orchestrator-current/1', 'kind': 'orchestrator-current', **ident(s),
           'capture_id': cid, 'turn_id': None, 'state': tstate, 'origin': origin,
           'overlap': False, 'updated_at': now, 'recent': [{'capture_id': cid, 'turn_id': None}]})
    return rec

def current_turn(s):
    path = Path(s['root'])/'.dev'/'attention'/'turns'/f'current.{inc_key(s)}.json'
    return json.loads(path.read_text()) if path.exists() else None

def live_write(s, *, tools=(), inflight=(), untracked=None, event='fixture'):
    dev = Path(s['root'])/'.dev'; now = precise(); cur = current_turn(s)
    rec = {'schema': 'cc-orchestrator-live/1', 'kind': 'orchestrator-live', **ident(s),
           'tmux_pane': '%0', 'agent': 'claude', 'native_session_id': 'fixture-native',
           'seq': int(time.time_ns()), 'updated_at': now,
           'caps': {'tool_start': True, 'subagents': True,
                    'bg_commands': {'requested': True, 'auto': False},
                    'child_events': False, 'mid_text': True},
           'turn': ({'capture_id': cur['capture_id'], 'origin': cur.get('origin'),
                     'harness_tag': None, 'started_at': now, 'state': cur.get('state')}
                    if cur else None),
           'last_event': {'name': event, 'at': now}, 'tools_open': list(tools), 'last_tool': None,
           'inflight': list(inflight), 'inflight_dropped': 0, 'untracked_bg': untracked,
           'tx': {'state': 'ok', 'path': '', 'dev': 0, 'ino': 0, 'offset': 0, 'at': now, 'dropped': 0}}
    write(dev/'attention'/'turns'/f'live.{inc_key(s)}.json', rec)
    return rec

def interim_write(s, text, key='fixture-interim'):
    cur = current_turn(s); cid = cur['capture_id']
    dev = Path(s['root'])/'.dev'; turn = dev/'attention'/'turns'/f'turn.{cid}.json'
    rec = json.loads(turn.read_text()); n = len(rec.get('interim') or []) + 1
    rel = f'.dev/attention/payloads/turn.{cid}.m{n:03d}.txt'; (Path(s['root'])/rel).write_text(text)
    rec.setdefault('interim', []).append({'n': n, 'key': key, 'at': precise(),
      'bytes': len(text.encode()), 'state': 'full', 'sha': __import__('hashlib').sha256(text.encode()).hexdigest()})
    write(turn, rec)

def tail_append(s, text, key='fixture-preview'):
    path = BASE/'home'/'.claude'/'projects'/'fixture'/'fixture-native.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists(): path.write_text('')
    offset = path.stat().st_size
    with path.open('a') as stream:
        stream.write(json.dumps({'type':'assistant', 'sessionId':'fixture-native', 'uuid':key,
          'timestamp':precise(), 'message':{'role':'assistant','content':[{'type':'text','text':text}]}}) + '\n')
    info = path.stat(); live_path = Path(s['root'])/'.dev'/'attention'/'turns'/f'live.{inc_key(s)}.json'
    rec = live_write(s, event='pretooluse')
    rec['tx'] = {'state':'ok','path':str(path),'dev':info.st_dev,'ino':info.st_ino,
                 'offset':offset,'at':precise(),'dropped':0}
    write(live_path, rec)

if args == ['web-contract-version']:
    print('forge-web-contract/1')
    raise SystemExit
state = load()
if name == 'tmux':
    if state.get('tmux_fail'):
        print('fixture tmux timeout', file=sys.stderr)
        raise SystemExit(1)
    if args[:1] == ['list-panes']:
        if state.get('pane_gone'):
            raise SystemExit
        if '-a' in args and '@forge-worker' in ' '.join(args):
            for i, s in enumerate(state['sessions'] if state.get('workers_mode') else []):
                for row in seat_rows(i, s):
                    print('\t'.join(row))
            raise SystemExit
        if '-a' in args:
            command = 'zsh' if state.get('agent_exited') else 'python3'
            for row in state['sessions']:
                print('\t'.join([row['id'], '0', '%0', command]))
        else:
            print('0\t%0')
        raise SystemExit
    if args[:1] == ['capture-pane']:
        screen = worker_screen(state, value('-t')) if state.get('workers_mode') else None
        print(screen if screen is not None else 'fixture pane\nctx: 10k (10%)')
        raise SystemExit
    if args[:1] == ['show-environment']:
        row = next((s for s in state['sessions'] if s['id'] == value('-t')), None)
        if args[-1:] == ['FORGE_WORKERS']:
            if row and row.get('roster'):
                print('FORGE_WORKERS=' + ','.join(row['roster']))
                raise SystemExit
            print('unknown variable: FORGE_WORKERS', file=sys.stderr)
            raise SystemExit(1)
        # D3 provenance, as a test producer stamps it
        for var, key in (('FORGE_PARENT_ROOT', 'parent_root'), ('FORGE_PARENT_SESSION', 'parent_session')):
            if row and row.get(key):
                print('%s=%s' % (var, row[key]))
        raise SystemExit
    for row in state['sessions']:
        print('\t'.join([row['name'], row['root'], row['id'], str(row['created'])]))
    raise SystemExit
if name == 'ps':                       # cc-worker-live-activity: FORGE_WEB_PS_BIN points here (never on PATH)
    for line in ps_rows(state):
        print(line)
    raise SystemExit
with (BASE/'stub.log').open('a') as handle:
    handle.write('\t'.join([name, *args])+'\n')
if args[:1] == ['end']:
    # Emulates lib/forge_end.py's `--dry-run`/real/`--finish` JSON contracts (schemas
    # forge-end-preview/1 and forge-end/1) well enough for a real click-through: facts and
    # will_close are read from the SAME fixture state `spawn` seeds (an open ask, an open
    # forge-log entry), so no extra setup is needed by a spec beyond resetFixture().
    if args[1:2] == ['--finish']:
        end_id = args[2]; reports = state.get('end_reports', {}); report = reports.get(end_id)
        if report is None:
            print(json.dumps({'reason': 'identity_unverifiable', 'detail': 'unknown end id'}), file=sys.stderr)
            raise SystemExit(3)
        print(json.dumps(report)); raise SystemExit
    sess_name = args[1]
    s = next((row for row in state['sessions'] if row['name'] == sess_name), None)
    if (s is None or value('--expected-session-id') != s['id']
            or value('--expected-incarnation') != str(s['created'])):
        print(json.dumps({'reason': 'identity_unverifiable', 'detail': 'fixture identity mismatch'}), file=sys.stderr)
        raise SystemExit(3)
    root = Path(s['root']); dev = root/'.dev'; att = dev/'attention'
    asks = []
    if att.exists():
        for f in sorted(att.glob('ask-*.json')):
            try: rec = json.loads(f.read_text())
            except (OSError, ValueError): continue
            if rec.get('session') == sess_name and 'closed' not in rec: asks.append(rec)
    log_path = dev/'proposals'/s['slug']/'forge-log.yml'; pending = []
    if log_path.exists():
        log_data = yaml.safe_load(log_path.read_text()) or {}
        for entry in log_data.get('entries') or []:
            if entry.get('response') is None and entry.get('session') == sess_name:
                pending.append({'kind': 'parked' if entry.get('parked_at') else 'running', 'slug': s['slug'],
                                 'stage': entry.get('stage', 'coding'), 'worker': entry.get('to', 'codex-a'),
                                 'parked_reason': None, 'uncommitted': False})
    will_close = pending + asks
    fact = lambda s_, d: {'state': s_, 'detail': d}
    facts = {
        'pipeline_running': fact('yes' if (dev/f'forge-context.{sess_name}.yml').exists() else 'no', ''),
        'worker_mid_stage': fact('yes' if any(r.get('kind') == 'running' for r in pending) else 'no', f'count={len(pending)}'),
        'open_questions': fact('yes' if asks else 'no', f'count={len(asks)}'),
        'infra_lock_held': fact('no', 'NOT_HELD'),
        'uncommitted_changes': fact('no', '0 changed or untracked paths'),
        'dev_tracked': fact('no', ''),
        'parked_or_blocked': fact('yes' if any(r.get('kind') == 'parked' for r in pending) else 'no', f'count={len(pending)}'),
    }
    if '--dry-run' in args:
        print(json.dumps({'schema': 'forge-end-preview/1', 'facts': facts, 'will_close': will_close,
                           'kept': ['worktree', 'branch', 'uncommitted files', 'untracked files', 'stashes',
                                    'proposals', 'QA artifacts', 'logs']}))
        raise SystemExit
    for rec in asks:
        src = att/(rec['ask_id']+'.json')
        if src.exists():
            archive_dir = att/'archive'; archive_dir.mkdir(parents=True, exist_ok=True)
            src.rename(archive_dir/src.name)
    if log_path.exists():
        log_data = yaml.safe_load(log_path.read_text()) or {}
        for entry in log_data.get('entries') or []:
            if entry.get('response') is None and entry.get('session') == sess_name:
                entry['response'] = 'FORGE_SUPERSEDED'
        log_path.write_text(yaml.safe_dump(log_data))
    ctx = dev/f'forge-context.{sess_name}.yml'
    if ctx.exists(): ctx.unlink()
    end_id = 'end-'+uuid.uuid4().hex[:10]
    components = {
        'identity': {'state': 'done', 'detail': 'matched'},
        'worktree': {'state': 'kept', 'detail': str(root)},
        'session_actions': {'state': 'nothing', 'detail': 'No backend action was running'},
        'tmux': {'state': 'done', 'detail': 'absent after kill rc=0'},
        'processes': {'state': 'done', 'detail': 'members=0 term=0 kill=0'},
        'deliveries': {'state': 'nothing', 'detail': 'count=0'},
        'broker': {'state': 'nothing', 'detail': 'not live at step 0'},
        'infra_lock': {'state': 'nothing', 'detail': 'NOT_HELD'},
        'pending_work': {'state': 'done' if pending else 'nothing', 'detail': f'count={len(pending)}'},
        'attention': {'state': 'nothing', 'detail': 'count=0'},
        'session_files': {'state': 'nothing', 'detail': 'count=0'},
        'verify': {'state': 'done', 'detail': 'recover dry-run empty'},
    }
    # command-center-end-session, qa-fix cycle 2 (V-1/V-2): a real journal on disk, as
    # lib/forge_end.py writes one, so a real rendered End notice (not just the operation
    # receipt) is reachable in e2e. `end_slow` holds back the terminal write for a moment so a
    # concurrent /api/fleet poll can observe the genuinely in-progress, partial component set
    # first (V-2); `end_partial` leaves one component unsettled, mirroring a result the journal
    # never marks `finished_at` for; `end_crash` (V2-1) simulates SIGKILL right after the tmux
    # kill: the journal stays unfinished and its recorded process is dead by the time anything
    # reads it, because this very call is that process and it is about to exit.
    if state.get('end_partial'):
        components['pending_work'] = {'state': 'unknown', 'detail': 'could not establish the owner of 1 entry'}
    # Mirrors lib/forge_end.py's `result()`/`final()` exactly: `finished_at` is set only for
    # `ended` and `not_ended` (B3); `partial` and `unknown` stay unfinished forever.
    RETRY = {'failed', 'unknown', 'pending'}
    tmux_state = components['tmux']['state']
    end_result = ('not_ended' if tmux_state == 'failed' else 'unknown' if tmux_state != 'done'
                  else 'partial' if any(v['state'] in RETRY for k, v in components.items() if k != 'tmux')
                  else 'ended')
    finished_now = stamp() if end_result in ('ended', 'not_ended') else None
    ends_dir = Path(os.environ.get('HOME', str(BASE/'home'))) / '.local' / 'state' / 'forge' / 'ends'
    journal_path = ends_dir / end_id / 'END.json'
    identity_dict = {'name': sess_name, 'session_id': s['id'], 'created': str(s['created']), 'root': str(root)}
    def journal(parts, *, finished_at, result, process):
        write(journal_path, {'schema': 'forge-end/1', 'end_id': end_id, 'identity': identity_dict,
            'session_key': None, 'started_at': stamp(), 'finished_at': finished_at, 'result': result,
            'process': process, 'components': parts, 'closed': will_close,
            'tracking': {'mode': 'ignored', 'planned_paths': [], 'changed_paths': []},
            'next_start': {'state': 'not_applicable', 'detail': 'regular root'}})
    if state.get('end_crash'):
        crashed = {k: components[k] for k in ('identity', 'worktree', 'session_actions', 'tmux')}
        journal(crashed, finished_at=None, result=None, process=own_process())
        report = {'end_id': end_id, 'components': crashed, 'closed': will_close}
        state.setdefault('end_reports', {})[end_id] = report
        state['sessions'] = [row for row in state['sessions'] if row['name'] != sess_name]
        save(state)
        print(json.dumps(report)); raise SystemExit
    if state.get('end_slow'):
        early = {k: components[k] for k in ('identity', 'worktree', 'session_actions') if k in components}
        journal(early, finished_at=None, result=None, process=own_process())
        # The collector only re-reads the ends directory every FAST_TICK_S (2s, collector.py);
        # a shorter sleep risks the fleet poll landing on either side of this window and never
        # observing the in-progress state at all. 3.5s guarantees at least one tick lands inside it.
        # This call's own process stays genuinely alive for the whole sleep, matching the pid
        # and start stamp just journaled, so a `running` check made during it reads true (V2-1).
        time.sleep(3.5)
    journal(components, finished_at=finished_now, result=end_result, process=own_process())
    report = {'end_id': end_id, 'components': components, 'closed': will_close}
    state.setdefault('end_reports', {})[end_id] = report
    state['sessions'] = [row for row in state['sessions'] if row['name'] != sess_name]
    save(state)
    print(json.dumps(report)); raise SystemExit
if args[:2] == ['board', '--json']:
    if state.get('board_busy'):
        print(json.dumps({'schema': 'cc-board/1', 'busy': True, 'unavailable_reason': 'state_lock_busy'}))
        raise SystemExit(75)
    rows = []
    for s in state['sessions']:
        rows.append({'condition': 'NEEDS-ASK', 'class': 'hot', 'state': 'needs-ask', 'session': s['name'],
          'root': s['root'], 'slug': s['slug'], 'stage': 'coding', 'incarnation': str(s['created']),
          'msg': s['slug']+' needs input', 'acked': bool(state.get('acked'))})
        if state.get('worker_perm'):
            rows.append({'condition': 'NEEDS-PERMISSION', 'class': 'hot', 'state': 'needs-input',
              'session': s['name'], 'root': s['root'], 'incarnation': str(s['created']),
              'msg': 'fixture · %s p2 — permission needed: Bash(rm -rf build)' % s['name'],
              'acked': False})
    print(json.dumps({'schema':'cc-board/1', 'generated_at':stamp(), 'heartbeat':stamp(),
      'heartbeat_age_s':0, 'stale':False, 'hot':rows, 'active':[], 'parked':[],
      'tasks': [], 'episodes': [], 'maintenance':{'rows':[{'condition':'OLD', 'root':str(BASE/'other'/'fixture'), 'msg':'outside fleet', 'acked':False}]}}))
    raise SystemExit
if args[:2] == ['worktree', 'ensure']:
    # Mirrors bin/forge cmd_worktree's contract (command-center-project-sessions): --dry-run
    # prints the PLAN lines launch.py parses; --print-path creates (or, when registered,
    # reuses) <root>/.forge-worktrees/<basename>-<session>, registers it the way git does
    # (<common>/worktrees/<id>/gitdir) and prints the path LAST. An unregistered folder already
    # at the target is rc 4 with no PLAN lines.
    session = value('--session'); top = Path(value('--from')).resolve()
    while not (top/'.git').exists() and top != top.parent:
        top = top.parent
    common = top/'.git'
    if common.is_file():
        pointer = Path(common.read_text().split(':', 1)[1].strip())
        common = (pointer/(pointer/'commondir').read_text().strip()).resolve() if (pointer/'commondir').exists() else pointer
        top = common.parent
    wt = top/'.forge-worktrees'/f'{top.name}-{session}'
    meta = common/'worktrees'/session
    registered = (meta/'gitdir').exists() and Path((meta/'gitdir').read_text().strip()).parent.resolve() == wt.resolve()
    if (wt.exists() or wt.is_symlink()) and not registered:
        print(f'forge worktree: target exists but is not a registered worktree of this repository: {wt}', file=sys.stderr)
        raise SystemExit(4)
    if '--dry-run' in args:
        print(f'PLAN worktree={wt}\nPLAN branch=forge/{session}\nPLAN base_ref=main\nPLAN base_sha=fixture')
        print('PLAN divergence tracked_dirty=%s untracked=%d ahead=0' % (
            'yes' if state.get('source_tracked_dirty') else 'no', int(state.get('source_untracked', 0))))
        raise SystemExit
    if not registered:
        meta.mkdir(parents=True, exist_ok=True); wt.mkdir(parents=True, exist_ok=True)
        (meta/'gitdir').write_text(f'{wt}/.git\n'); (meta/'commondir').write_text('../..\n')
        (wt/'.git').write_text(f'gitdir: {meta}\n')
    for sub in ('attention/payloads', 'attention/archive', 'forge-tmp/callbacks', 'proposals'):
        (wt/'.dev'/sub).mkdir(parents=True, exist_ok=True)
    print(wt); raise SystemExit
if args[:1] in (['spawn'], ['seed-session']):
    root = value('--root'); chosen = value('--name', 'forge-e2e')
    existing = next((s for s in state['sessions'] if s['root'] == root), None) if args[0] == 'spawn' else None
    if existing:
        if existing['root'] != root:
            print('name collision', file=sys.stderr); raise SystemExit(1)
        print('ENSURE @'+existing['name']); raise SystemExit
    if any(s['name'] == chosen for s in state['sessions']):
        print('name collision', file=sys.stderr); raise SystemExit(1)
    slug = 'alpha' if not state['sessions'] else 'beta'
    s = {'name':chosen, 'root':root, 'id':state.pop('next_id', '$'+str(len(state['sessions'])+4)), 'created':1700000000, 'slug':slug}
    for flag, key in (('--parent-root', 'parent_root'), ('--parent-session', 'parent_session')):
        if value(flag): s[key] = value(flag)
    state['sessions'].append(s);save(state)
    dev=Path(root)/'.dev'
    (dev/f'forge-context.{chosen}.yml').write_text(yaml.safe_dump({'active_pipeline':slug, 'next_stage':'qa'}))
    (dev/f'forge-status.{chosen}.md').write_text('Status evidence for '+slug)
    p=dev/'proposals'/slug;p.mkdir(parents=True,exist_ok=True)
    (p/'problem-statement.md').write_text('# Objective\n\nBuild the '+slug+' capability for operators.\n')
    entry={'timestamp':'2026-09-14T10:00:00Z','stage':'coding','session':chosen,'incarnation':str(s['created']),'response':None,'to':'codex-a'}
    (p/'forge-log.yml').write_text(yaml.safe_dump({'entries':[entry]}))
    callback={**{k:v for k,v in entry.items() if k not in ('response','to')},'slug':slug,'status':'BLOCKED','worker':'codex-a','callback_id':'cb-'+slug,'selected_pending_timestamp':entry['timestamp'],'message':'callback'}
    (dev/'forge-tmp'/'callbacks'/f"{slug}-coding.{s['name']}.{s['created']}.callback").write_text(yaml.safe_dump(callback,sort_keys=False))
    write(dev/'attention'/f'ask-{slug}.json',{'schema':'cc-ask/1','event':'ask','ask_id':'ask-'+slug,'session':chosen,'root':root,'emitted_at':stamp(),'slug':slug,'stage':'coding','mode':'session-scope','question_sha256':'abc','question_text':'Choose a path for '+slug,'question_snippet':'Choose a path'})
    print('SPAWNED @'+chosen);raise SystemExit
if args[:1] == ['dispatch']:
    chosen=args[1].removeprefix('@');s=next(s for s in state['sessions'] if s['name']==chosen)
    if value('--expected-session-id')!=s['id'] or value('--expected-incarnation')!=str(s['created']):
        print('identity changed',file=sys.stderr);raise SystemExit(1)
    time.sleep(0.2)
    text=args[-1];did='cc-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:6];dev=Path(s['root'])/'.dev'
    print(f'dispatch_id={did} mode=inline', file=sys.stderr)
    at=precise();drel=f'.dev/attention/payloads/display.{did}.txt'
    (Path(s['root'])/drel).write_text(text)
    write(dev/'attention'/f'dispatch-{did}.json',{'schema':'cc-dispatch/1','event':'dispatch','session':chosen,'root':s['root'],'dispatch_id':did,'dispatched_at':stamp(),'instruction_snippet':text,'sender':'seat',
          'target_pane':0,'session_id':s['id'],'session_created':str(s['created']),'identity':'exact','dispatched_at_precise':at,
          'delivery':'unconfirmed' if state.get('hold_turns') else 'queued','delivery_at':at,
          'display_path':drel,'display_state':'full','display_bytes':len(text.encode()),'display_raw_bytes':len(text.encode())})
    reply='reply: '+text
    rel=f'.dev/attention/payloads/response.{did}.txt'
    (Path(s['root'])/rel).write_text(reply)
    capture={}
    if not state.get('hold_turns'):
        time.sleep(0.01)
        cid=capture_id();turn_write(s,cid,origin='dispatch',tstate='complete',dispatch_ids=[did],assistant=reply)
        capture={'capture_id':cid,'session_id':s['id'],'session_created':str(s['created'])}
    write(dev/'attention'/f'stop.{chosen}.json',{'event':'stop','session':chosen,'root':s['root'],'emitted_at':stamp(),'snippet':reply,'response_paths':[rel],'response_dispatch_ids':[did],'truncated':False,'full_bytes':len(reply.encode()),**capture})
    ask=value('--answers')
    if ask:
        path=dev/'attention'/f'{ask}.json'
        if path.exists(): path.rename(dev/'attention'/'archive'/path.name)
        print('answer archived cleanup=consumed')
    print(f'DISPATCHED @{chosen} pane=0 sender=seat dispatch_id={did}')
    raise SystemExit
if 'park' in args:
    s=next(s for s in state['sessions'] if s['name']==value('--target-session'))
    root=Path(s['root']);slug=value('--slug');path=root/'.dev'/'proposals'/slug/'forge-log.yml'
    data=yaml.safe_load(path.read_text());entry=data['entries'][0]
    import hashlib
    callback=root/'.dev/forge-tmp/callbacks'/f"{slug}-coding.{s['name']}.{s['created']}.callback"
    cb=yaml.safe_load(callback.read_text()) if callback.exists() else None
    expected_hash=hashlib.sha256(callback.read_bytes()).hexdigest() if cb else 'none'
    if (value('--expected-session-id') != s['id'] or value('--expected-incarnation') != str(s['created'])
            or value('--expected-pending-ts') != str(entry['timestamp'])
            or value('--expected-callback-id') != (cb['callback_id'] if cb else 'none')
            or value('--expected-callback-sha256') != expected_hash):
        print('expected identity or callback changed',file=sys.stderr);raise SystemExit(1)
    if '--resolve' in args:
        if not entry.get('parked_at'): raise SystemExit(1)
        entry['response']='resolved'
        if callback.exists(): callback.unlink()
        print('PARK_RESOLVED')
    else:
        if not cb or cb['status'] != 'BLOCKED': raise SystemExit(1)
        entry['parked_at']=stamp();cb['status']='PARKED'
        callback.write_text(yaml.safe_dump(cb,sort_keys=False))
        print('PARKED entry lock_release_state=RELEASED')
    path.write_text(yaml.safe_dump(data));raise SystemExit
if args[:1] in (['turn-start'], ['turn-complete'], ['perm'], ['event'], ['tool-start'], ['tool-end'],
                ['interim'], ['tail-append'], ['agent-start'], ['agent-stop'], ['harness-turn'], ['pane-gone'],
                ['agent-exited'], ['untracked-background'], ['queue-message'], ['stage-complete']):
    s=next(s for s in state['sessions'] if s['name']==value('--name'))
    dev=Path(s['root'])/'.dev'
    if args[0] == 'turn-start':        # direct terminal turn, working
        turn_write(s, capture_id(), origin='terminal', tstate='working', owner=value('--text', 'typed in the terminal'))
    elif args[0] == 'turn-complete':   # completes the CURRENT working turn
        cur=current_turn(s);path=dev/'attention'/'turns'/f"turn.{cur['capture_id']}.json"
        rec=json.loads(path.read_text())
        owner=None
        if rec.get('owner_payload'): owner=(Path(s['root'])/rec['owner_payload']).read_text()
        turn_write(s, cur['capture_id'], origin=rec['origin'], tstate='complete', dispatch_ids=rec['dispatch_ids'],
                   owner=owner, assistant=value('--text', 'done'), started=rec['started_at'], interim=rec.get('interim'))
    elif args[0] == 'tool-start':
        live_write(s, event='pretooluse', tools=[{'id': 'fixture-tool', 'tool': 'Bash',
          'summary': value('--summary', 'pytest -q'), 'started_at': precise()}])
    elif args[0] == 'tool-end':
        live_write(s, event='posttooluse')
    elif args[0] == 'interim':
        interim_write(s, value('--text', 'Intermediate update'), value('--key', 'fixture-interim'))
        live_write(s, event='pretooluse')
    elif args[0] == 'tail-append':
        tail_append(s, value('--text', 'Unpersisted preview'), value('--key', 'fixture-preview'))
    elif args[0] == 'agent-start':
        live_write(s, event='subagentstart', inflight=[{'id': 'fixture-agent', 'kind': 'agent',
          'label': value('--label', 'digest agent'), 'started_at': precise(), 'last_seen_at': precise()}])
    elif args[0] == 'agent-stop':
        live_write(s, event='subagentstop')
    elif args[0] == 'harness-turn':
        cid = capture_id(); turn_write(s, cid, origin='harness', tstate='working')
        live_write(s, event='userpromptsubmit')
    elif args[0] in ('pane-gone', 'agent-exited'):
        state[args[0].replace('-', '_')] = True; save(state)
    elif args[0] == 'untracked-background':
        progress = dev/'proposals'/s['slug']/'forge-log.yml'
        progress_data = yaml.safe_load(progress.read_text())
        progress_data['entries'][0]['response'] = 'complete'
        progress.write_text(yaml.safe_dump(progress_data))
        callback = dev/'forge-tmp'/'callbacks'/f"{s['slug']}-coding.{s['name']}.{s['created']}.callback"
        if callback.exists(): callback.unlink()
        turn_write(s, capture_id(), origin='terminal', tstate='complete', owner='background request', assistant='started')
        live_write(s, event='posttooluse', untracked={'kind': 'background command', 'at': precise()})
    elif args[0] == 'queue-message':   # a seat message pane 0 has not picked up yet: queued, no turn
        did='cc-'+uuid.uuid4().hex[:10];at=precise();text=value('--text','queued message')
        drel=f'.dev/attention/payloads/display.{did}.txt'
        (Path(s['root'])/drel).write_text(text)
        write(dev/'attention'/f'dispatch-{did}.json',{'schema':'cc-dispatch/1','event':'dispatch','session':s['name'],'root':s['root'],'dispatch_id':did,'dispatched_at':stamp(),'instruction_snippet':text,'sender':'seat',
              'target_pane':0,'session_id':s['id'],'session_created':str(s['created']),'identity':'exact','dispatched_at_precise':at,
              'delivery':'queued','delivery_at':at,'display_path':drel,'display_state':'full','display_bytes':len(text.encode()),'display_raw_bytes':len(text.encode())})
    elif args[0] == 'stage-complete':  # the context file records a completed stage (as forge-bridge writes it)
        (dev/f"forge-context.{s['name']}.yml").write_text(yaml.safe_dump({'active_pipeline':value('--slug',s['slug']),
            'last_stage_completed':value('--stage','verify'),'last_stage_status':value('--status','done'),
            'last_worker':value('--worker','claude-sonnet'),'next_stage':'qa','updated_at':stamp()}))
    elif args[0] == 'perm':            # pane-0 AskUserQuestion permission, exact identity
        q=value('--question','Pick one');opts=(value('--options','a,b')).split(',')
        write(dev/'attention'/('perm.%s.%s.json' % (s['name'], uuid.uuid4().hex[:8])),   # parenthesised: `/` and `%` share precedence, so Path % tuple raised TypeError
              {'schema':'cc-attention/1','event':'permissionrequest','variant':'permission','session':s['name'],'root':s['root'],
               'pane_index':'0','role':'orchestrator','emitted_at':stamp(),'emitted_at_precise':precise(),
               'session_id':s['id'],'session_created':str(s['created']),'state':'needs-input',
               'tool_name':'AskUserQuestion','command':'','command_hash':'00000000',
               'question_snippet':q,'question_options':opts,'question_count':1})
    else:                              # session-proved orchestrator event line
        log=dev/'forge-tmp'/'orchestrator-events.log';log.parent.mkdir(parents=True,exist_ok=True)
        with log.open('a') as handle:
            handle.write('%s: pipeline=%s stage=%s worker=%s pending_timestamp=2026-09-14T10:00:00Z event_at=%s event_session=%s event_session_id=%s event_incarnation=%s\n'
                         % (value('--type','DISPATCH'), value('--slug', s['slug']), value('--stage','coding'),
                            value('--worker','codex-a'), stamp(), s['name'], s['id'], s['created']))
    print('OK');raise SystemExit
if args[:1] in (['worker-mode'], ['worker-screen'], ['worker-bg'], ['worker-kill'], ['worker-exit']):
    if args[0] == 'worker-mode':
        state['workers_mode'] = '--off' not in args
        save(state); print('OK'); raise SystemExit
    s = next(s for s in state['sessions'] if s['name'] == value('--name'))
    label = value('--seat', 'claude-opus'); st = seat_state(s, label)
    if args[0] == 'worker-screen':
        st['screen'] = value('--screen', 'idle')
    elif args[0] == 'worker-bg':
        st['bg'] = '--off' not in args
    elif args[0] == 'worker-kill':
        st['gone'] = True
    elif args[0] == 'worker-exit':
        st['exited'] = True
    save(state); print('OK'); raise SystemExit
if args[:1] == ['ack']:
    state['acked']=True;save(state)
    print('  acked: NEEDS-ASK  alpha needs input')
    print("Acknowledged 1 condition(s) for '%s'." % args[1]);raise SystemExit
if args[:1] == ['asks'] and args[1:2] in (['dismiss'], ['close']):
    # Minimal real-click -> real-subprocess coverage for Dismiss (I-A03): archive the ask
    # record and remove it from the open set, same as the real `forge asks` close path.
    sub=args[1];ask_id=args[2] if len(args) > 2 else None;root=value('--root')
    if not ask_id or not root:
        print('fixture refuses unknown argv',file=sys.stderr);raise SystemExit(2)
    path=Path(root)/'.dev'/'attention'/(ask_id+'.json')
    if not path.exists():
        print('UNKNOWN: %s — unknown ask id' % ask_id);raise SystemExit(4)
    record=json.loads(path.read_text())
    via='app_dismiss' if sub == 'dismiss' and value('--by') == 'app' else ('cli_dismiss' if sub == 'dismiss' else 'asker_close')
    record['closed']={'schema':'cc-ask-close/1','kind':'dismissed' if sub == 'dismiss' else 'answered',
                       'via':via,'at':stamp(),'actor':{'who':'owner','tool':'forge'},
                       'reason':value('--reason') or value('--note') or ''}
    write(path.parent/'archive'/path.name,record)
    path.unlink()
    print('CLOSED: %s closed by %s' % (ask_id,via));raise SystemExit(0)
print('fixture refuses unknown argv',file=sys.stderr)
raise SystemExit(2)