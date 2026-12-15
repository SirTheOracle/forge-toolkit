"""Run both watcher capture implementations against the same scripted tmux."""

import datetime
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WATCH = ROOT / 'bin/forge-watch'
BASELINE = '060319f'

TMUX = '''#!/usr/bin/env python3
import json
import os
import sys
import time
from pathlib import Path

root = Path(os.environ['PPV_CAPTURE_FIXTURE'])
args = sys.argv[1:]
if args[:1] == ['-u']:
    args.pop(0)
query = args[0]

def log(message):
    with (root / 'tmux.log').open('a') as fh:
        fh.write(message + '\\n')

log(query)
if query == 'list-sessions':
    format = args[-1]
    fields = ['forge-test', str(root / 'project')]
    if '#{session_created}' in format:
        fields += ['$1', '1780000000']
    print(*fields, sep='\\t')
elif query == 'list-panes':
    for row in json.loads((root / 'panes.json').read_text()):
        print(*(row if '#{pane_id}' in args[-1] else (row[0], row[2])), sep='\\t')
elif query == 'capture-pane':
    assert args[1] == '-pt' and args[3:] == ['-S', '-200'], args
    target = args[2]
    panes = json.loads((root / 'panes.json').read_text())
    if not target.startswith('%'):
        pane = next((row[3] for row in panes if f'{row[0]}:0.{row[2]}' == target and row[1] == '0'), None)
        if pane is None:
            sys.exit(1)
    else:
        pane = target
    log(f'begin {pane}')
    time.sleep(float(os.environ.get('PPV_CAPTURE_DELAY', '0')))
    sys.stdout.buffer.write((root / f'{pane}.txt').read_bytes())
    log(f'captured {pane}')
else:
    sys.exit(1)
'''


class TestPaneCapture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='forge-pane-capture-')
        self.addCleanup(temp.cleanup)
        self.scratch = Path(temp.name).resolve()
        self.project = self.scratch / 'project'
        (self.project / '.dev' / 'attention').mkdir(parents=True)
        (self.scratch / 'tmux-pids.tsv').touch()
        stub = self.scratch / 'tmux'
        stub.write_text(TMUX)
        stub.chmod(0o700)
        self.env = {
            key: value for key, value in os.environ.items()
            if not key.startswith('FORGE_WATCH_') and key != 'FORGE_BROKER_BIN'
        }
        self.env.update(
            PATH=f"{self.scratch}:{os.environ['PATH']}",
            PPV_CAPTURE_FIXTURE=str(self.scratch),
            FORGE_WATCH_CONFIG_DIR=str(self.scratch / 'config'),
            FORGE_WATCH_SINK_CAPTURE=str(self.scratch / 'notifications'),
            FORGE_WATCH_TMUX_PANE_PIDS=str(self.scratch / 'tmux-pids.tsv'),
            FORGE_WATCH_EPISODE_SETTLE_S='120',
        )
        self.tmux_log = self.scratch / 'tmux.log'
        self.tmux_log.touch()

    def panes(self, rows):
        (self.scratch / 'panes.json').write_text(json.dumps([
            ['forge-test', str(window), str(index), pane, '11', '100', 'claude', worker, '']
            for window, index, pane, worker in rows
        ]))
        for _, _, pane, _ in rows:
            screen = self.scratch / f'{pane}.txt'
            if not screen.exists():
                screen.write_text(f'{pane} baseline screen\n')

    def watcher(self, binary=WATCH, *, mode='check', cache='current', **extra):
        args = ['status', '--board', '--json'] if mode == 'status' else ['check']
        completed = subprocess.run(
            [str(binary), *args], cwd=self.project, check=True, capture_output=True, text=True,
            env={**self.env, 'FORGE_WATCH_CACHE_DIR': str(self.scratch / cache), **extra},
            timeout=15,
        )
        return json.loads(completed.stdout) if mode == 'status' else None

    def cache(self, name):
        return json.loads((self.scratch / name / 'state.json').read_text())

    def test_tmux_stub_baseline_window_zero_digests_and_episode_churn(self):
        """T-PPV-TMUX-STUB: pin legacy digest and episode behavior."""
        try:
            blob = subprocess.check_output(
                ['git', 'show', f'{BASELINE}:bin/forge-watch'], cwd=ROOT, stderr=subprocess.PIPE,
            )
        except subprocess.CalledProcessError:
            self.skipTest(f'baseline revision {BASELINE} unreachable (shallow clone?)')
        baseline = self.scratch / 'baseline-watch'
        baseline.write_bytes(blob)
        baseline.chmod(0o700)
        self.panes([(1, 2, '%22', 'claude-sonnet'), (0, 2, '%2', 'claude-sonnet'),
                    (0, 3, '%3', ''), (1, 6, '%26', '')])
        stop = self.project / '.dev/attention/wstop.forge-test.p2.turn.json'
        emitted = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=180)
        stop.write_text(json.dumps({
            'event': 'stop', 'session': 'forge-test', 'pane_index': '2',
            'emitted_at': emitted.isoformat(), 'task_id': 'turn', 'snippet': 'fixture turn',
        }))
        variants = [(baseline, 'baseline'), (WATCH, 'current')]
        for binary, key in variants:
            self.watcher(binary, cache=key)
        expected = {
            f'{self.project}\tforge-test\t{index}': hashlib.sha256(
                (self.scratch / f'{pane}.txt').read_bytes(),
            ).hexdigest()
            for index, pane in ((2, '%2'), (3, '%3'))
        }
        self.assertEqual(self.cache('baseline')['pane_snapshots'], expected)
        self.assertEqual(self.cache('current')['pane_snapshots'], expected)
        for cache in ('baseline', 'current'):
            self.assertEqual(len(self.cache(cache)['pane_snapshots']), 2)

        def episode(binary, key):
            row, = self.watcher(binary, mode='status', cache=key)['episodes']
            return (row['episode_id'], row['state'], row['output_active'], row['output_changed'])

        self.assertEqual(episode(*variants[0]), episode(*variants[1]))
        (self.scratch / '%22.txt').write_text('a same-index window-1 pane changed\n')
        self.assertEqual(episode(*variants[0]), episode(*variants[1]))
        self.assertEqual(episode(*variants[1])[1:], ('settled', False, False))
        (self.scratch / '%2.txt').write_text('the original window-0 pane changed\n')
        self.assertEqual(episode(*variants[0]), episode(*variants[1]))
        self.assertEqual(episode(*variants[1])[1:], ('in_progress', True, True))
        for binary, key in variants:
            self.watcher(binary, cache=key)
        self.assertEqual(self.cache('baseline')['pane_snapshots'],
                         self.cache('current')['pane_snapshots'])
        self.assertEqual(episode(*variants[0]), episode(*variants[1]))
        self.assertEqual(episode(*variants[1])[1:], ('in_progress', True, False))

    def test_fair_capture_order_and_new_pane_priority(self):
        """T-PPV-FAIR. Leave positive scheduling margin within the 2 s deadline."""
        rows = [(0, i, f'%{i}', '' if i else 'claude-opus') for i in range(9)]
        self.panes(rows)
        options = {'FORGE_WATCH_PANE_CAPTURE_BUDGET_S': '2', 'PPV_CAPTURE_DELAY': '0.48'}
        progress = []
        for check in range(3):
            self.watcher(**options)
            state = self.cache('current')['pane_capture_at']
            progress.append({pane for pane, stamp in state.items() if stamp['at']})
            if check == 0:
                self.assertIn('%0', progress[0])
                self.assertGreaterEqual(len(progress[0]), 3)
                self.assertLess(len(progress[0]), len(rows))
        self.assertEqual(progress[-1], {row[2] for row in rows})
        self.assertTrue(all(a < b for a, b in zip(progress, progress[1:]) if len(a) < len(rows)))
        self.panes(rows[1:] + [(1, 2, '%90', '')])
        self.tmux_log.write_text('')
        self.watcher(**options)
        completed = [
            line.removeprefix('captured ')
            for line in self.tmux_log.read_text().splitlines() if line.startswith('captured ')
        ]
        self.assertEqual(completed[0], '%90')
        self.assertNotIn('%0', self.cache('current')['pane_capture_at'])
        before = self.cache('current')['pane_capture_at']
        self.watcher(mode='status', **options)
        self.assertEqual(self.cache('current')['pane_capture_at'], before)

    def test_budget_zero_skips_pane_inventory(self):
        """T-PPV-KILL capture seam. Hook-only cases run in the reconciliation group."""
        self.panes([(0, 1, '%1', 'claude-opus')])
        self.watcher(FORGE_WATCH_PANE_CAPTURE_BUDGET_S='0')
        calls = self.tmux_log.read_text().splitlines()
        self.assertEqual(calls, ['list-sessions'])
        self.assertEqual(self.cache('current')['pane_snapshots'], {})


if __name__ == '__main__':
    unittest.main()
