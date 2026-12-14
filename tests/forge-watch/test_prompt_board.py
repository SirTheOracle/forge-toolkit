"""Exercise the actual watcher as a headless reader of scratch panes and hook records."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import site
import subprocess
import sys
import tempfile
import unittest

TOOLKIT = Path(__file__).resolve().parents[2]
SESS = 'forge-prompt-proof'
MENU = 'Run preview command\n ❯ 1. Yes\n   2. No\n'
CODEX = MENU.replace('❯', '›')
IDLE = '❯\n'

def iso(delta):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=delta)).isoformat()

class PromptBoard(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home / 'project'
        self.att = self.root / '.dev/attention'
        self.att.mkdir(parents=True)
        self.panes = self.home / 'panes'
        self.panes.mkdir()
        self.listing = self.panes / 'panes.tsv'
        self.session_list = self.home / 'sessions.tsv'
        self.sessions(str(self.root))
        self.rows_by_pane = {}
        self.bin = TOOLKIT / 'bin/forge-watch'
        self.cache = self.home / 'cache'
        self.sink = self.home / 'rings'
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('FORGE_')}
        self.env.update(HOME=str(self.home), PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ['PATH'],
                        PYTHONUSERBASE=site.getuserbase(), FORGE_WATCH_CACHE_DIR=str(self.cache), FORGE_WATCH_CONFIG_DIR=str(self.home / 'config'),
                        FORGE_WATCH_TMUX_LIST=str(self.session_list), FORGE_WATCH_PANE_SCREEN_DIR=str(self.panes),
                        FORGE_WATCH_TMUX_PANE_PIDS=str(self.home / 'no-probe'),
                        FORGE_WATCH_SINK_CAPTURE=str(self.sink),
                        FORGE_IDLE_PROMPTS_FILE=str(TOOLKIT / 'config/idle-prompts.yml'))

    def sessions(self, raw, created=101):
        self.session_list.write_text(f'{SESS}\t{raw}\t$17\t{created}\n')

    def pane(self, pid, pane, text, *, window=0, cli='claude', worker='claude-sonnet', provider='', width=80):
        self.rows_by_pane[pid] = (SESS, window, pane, pid, 11, width, cli, worker, provider)
        self.listing.write_text(''.join('\t'.join(map(str, row)) + '\n' for row in self.rows_by_pane.values()))
        (self.panes / (pid + '.txt')).write_text(text)

    def record(self, filename, *, pane=0, age=15, event='permissionrequest', **fields):
        path = self.att / filename
        path.write_text(json.dumps(dict(schema='cc-attention/1', event=event, session=SESS,
                                        pane_index=str(pane), emitted_at=iso(-age), **fields)))
        return path

    def worker_perm(self, *, pane=1, pid='%1', command='Run preview command', **fields):
        digest = hashlib.sha256(command.encode()).hexdigest()
        return self.record(f'wperm.{SESS}.p{pane}.delivery-test.{digest[:12]}.json',
                           pane=pane, tmux_pane=pid, command=command, command_hash=digest,
                           tool_name='Bash', **fields)

    def notification(self, *, pane=1, pid='%1', message='Run preview command',
                     kind='permission_prompt', age=10, incarnation='101'):
        filename = f'wnotify.{SESS}.p{pane}.json' if pane else f'notify-blocking.{SESS}.json'
        return self.record(filename, age=age, pane=pane, event='notification', message=message,
                           notification_type=kind, tmux_pane=pid, session_incarnation=incarnation)

    def run_watch(self, *args):
        return subprocess.check_output(['bash', str(self.bin), *args], env=self.env, cwd=self.root, text=True)

    def board(self):
        return json.loads(self.run_watch('status', '--board', '--json'))

    def check(self):
        self.run_watch('check')

    def prompts(self, board=None):
        return [r for r in (board or self.board())['hot'] if r['condition'] == 'NEEDS-PERMISSION']

    def rings(self):
        if not self.sink.exists():
            return []
        return [line for line in self.sink.read_text().splitlines() if 'forge · NEEDS-PERMISSION\t' in line]

    def test_first_check_and_every_pane_even_when_path_is_empty(self):
        self.sessions('')
        self.pane('%1', 0, CODEX, cli='codex', worker='')
        self.pane('%2', 2, MENU)
        self.pane('%3', 2, CODEX, window=1, cli='codex', worker='')
        self.check()
        rows = self.prompts()
        self.assertEqual({('0', '0', '%1'), ('0', '2', '%2'), ('1', '2', '%3')},
                         {(r['window'], r['pane'], r['pane_id']) for r in rows})
        self.assertTrue(all(r['source'] == 'screen' and r['root'] == str(self.root) for r in rows))
        self.assertEqual(3, len(self.rings()))
        cache = json.loads((self.cache / 'state.json').read_text())
        key = f'{self.root}\t{SESS}\t2'
        self.assertEqual(hashlib.sha256(MENU.encode()).hexdigest(), cache['pane_snapshots'][key])

    def test_unknown_changes_text_and_resets_on_idle_or_exit(self):
        self.pane('%1', 1, 'Fill out the current form\n')
        self.check()
        self.assertEqual([], self.prompts())
        self.pane('%1', 1, 'Fill out the next form\n')
        self.assertEqual([], self.prompts())
        self.check()
        self.assertEqual('unknown-screen', self.prompts()[0]['source'])
        self.assertIn('next form', self.prompts()[0]['prompt_text'])
        self.pane('%1', 1, 'Fill out the final form\n')
        self.check()
        self.assertEqual(1, len(self.rings()))
        self.pane('%1', 1, IDLE)
        self.assertEqual([], self.prompts())
        self.check()
        self.pane('%1', 1, 'Unknown again')
        self.check()
        self.assertEqual([], self.prompts())
        self.pane('%1', 1, 'Shell login prompt', cli='zsh')
        self.check()
        self.check()
        self.assertEqual([], self.prompts())

    def test_corrupt_prompt_cache_keeps_the_hook_board(self):
        self.pane('%1', 1, MENU)
        self.worker_perm()
        self.check()
        path = self.cache / 'state.json'
        state = json.loads(path.read_text())
        state['pane_verdict']['%1'] = 'malformed'
        path.write_text(json.dumps(state))
        board = self.board()
        self.assertEqual('hook', self.prompts(board)[0]['source'])
        self.assertEqual([], board['meta']['retired_records'])
        self.assertIn('PROMPT-CLASSIFIER-DEGRADED',
                      {row['condition'] for row in board['maintenance']['rows']})
        self.check()
        self.check()
        recovered = self.board()
        self.assertEqual('hook+screen', self.prompts(recovered)[0]['source'])
        self.assertNotIn('PROMPT-CLASSIFIER-DEGRADED',
                         {row['condition'] for row in recovered['maintenance']['rows']})

    def test_new_session_does_not_inherit_ack_on_reused_pane_id(self):
        self.pane('%1', 1, MENU)
        self.check()
        self.run_watch('ack', SESS)
        self.sessions(str(self.root), created=102)
        self.assertFalse(self.prompts()[0]['acked'])
        self.check()
        self.assertEqual(2, len(self.rings()))

    def test_empty_path_notification_requires_exact_pane_and_incarnation(self):
        self.sessions('')
        self.pane('%1', 1, 'Unrecognised preliminary screen')
        root = self.home / 'another-root'
        directory = root / '.dev' / 'attention'
        directory.mkdir(parents=True)
        roots = self.home / 'roots'
        roots.write_text(str(root) + '\n')
        self.env['FORGE_WATCH_ROOTS_FILE'] = str(roots)
        note = self.notification(incarnation='100')
        saved = directory / note.name
        note.replace(saved)
        self.assertEqual([], self.prompts())
        contents = json.loads(saved.read_text())
        contents['session_incarnation'] = '101'
        saved.write_text(json.dumps(contents))
        row, = self.prompts()
        self.assertEqual(('notification', '%1', False),
                         (row['source'], row['pane_id'], row['root_path_known']))

    # T-PPV-N2: assert against a private config copy with retirement_corpus_verified
    # forced true, never the toolkit's own committed config/prompt-screens.yml — a
    # later operator calibration there must never silently change what this proves
    # (impl-review B-N2 / forge-log.yml A-N2).
    def force_retirement_corpus_verified(self):
        local = self.isolated_prompt_table()
        original = (TOOLKIT / 'config/prompt-screens.yml').read_text()
        local.write_text(re.sub(r'retirement_corpus_verified:\s*\S+',
                                'retirement_corpus_verified: true', original))

    def test_two_idle_captures_retire_both_roles_and_hold_through_new_modal(self):
        self.force_retirement_corpus_verified()
        self.pane('%0', 0, MENU)
        self.pane('%1', 1, MENU)
        older = self.record(f'perm.{SESS}.older.json', age=30, command_hash='older')
        current = self.record(f'perm.{SESS}.newer.json', age=20, command_hash='newer')
        worker = self.worker_perm()
        self.assertEqual({'hook+screen'}, {r['source'] for r in self.prompts()})
        self.assertEqual(2, len(self.prompts()))
        self.check()
        self.pane('%0', 0, IDLE)
        self.pane('%1', 1, IDLE)
        self.check()
        self.assertEqual(2, len(self.prompts()))
        self.check()
        board = self.board()
        self.assertEqual([], self.prompts(board))
        self.assertEqual({str(current), str(worker)}, {r['file'] for r in board['meta']['retired_records']})
        self.assertTrue(older.exists() and current.exists() and worker.exists())
        self.pane('%1', 1, MENU.replace('preview', 'new'))
        self.assertEqual('screen', self.prompts()[0]['source'])

    def test_screen_replaces_hook_when_dialog_signature_changes(self):
        self.force_retirement_corpus_verified()
        self.pane('%1', 1, MENU)
        old = self.worker_perm()
        self.check()
        self.assertEqual('hook+screen', self.prompts()[0]['source'])
        self.pane('%1', 1, MENU.replace('preview', 'different'))
        self.check()
        board = self.board()
        self.assertEqual('screen', self.prompts(board)[0]['source'])
        self.assertEqual(str(old), board['meta']['retired_records'][0]['file'])
        self.assertEqual(2, len(self.rings()))

    def test_notifications_sidecar_identity_expiry_and_retirement(self):
        self.force_retirement_corpus_verified()
        self.pane('%0', 0, 'Unrecognised form at the seat')
        original = self.notification(pane=0, pid='%0')
        self.record(f'notify.{SESS}.json', event='notification', notification_type='idle_prompt', age=1)
        self.assertEqual('notification', self.prompts()[0]['source'])
        self.check()
        self.pane('%0', 0, IDLE)
        self.check()
        self.pane('%0', 0, 'A separate screen')
        self.assertEqual([], self.prompts())
        self.assertTrue(original.exists())
        for pane_id, incarnation, age in (('%99', '101', 10), ('%0', '99', 10), ('%0', '101', 901)):
            self.notification(pane=0, pid=pane_id, incarnation=incarnation, age=age)
            self.assertEqual([], self.prompts())
        self.notification(pane=0, pid='%0')
        self.record(f'stop.{SESS}.json', event='stop', age=1)
        self.assertEqual([], self.prompts())

    def test_zero_budget_keeps_uncaptured_hook_and_notification(self):
        self.pane('%1', 1, MENU)
        self.pane('%2', 2, MENU)
        self.worker_perm()
        self.notification(pane=2, pid='%2')
        self.env['FORGE_WATCH_PANE_CAPTURE_BUDGET_S'] = '0'
        self.check()
        rows = self.prompts()
        self.assertEqual({('1', 'hook'), ('2', 'notification')},
                         {(r['pane'], r['source']) for r in rows})
        self.assertTrue(all('pane_id' not in row for row in rows))

    def test_notification_handoff_requires_content_evidence(self):
        self.pane('%1', 1, 'Unrecognised preliminary screen')
        self.notification()
        self.check()
        self.run_watch('ack', SESS)
        self.pane('%1', 1, MENU)
        self.check()
        self.assertEqual('screen', self.prompts()[0]['source'])
        self.assertEqual(1, len(self.rings()))
        self.worker_perm()
        self.check()
        self.assertEqual('hook+screen', self.prompts()[0]['source'])
        self.assertEqual(1, len(self.rings()))
        self.pane('%1', 1, MENU.replace('preview', 'new'))
        self.check()
        self.assertEqual(2, len(self.rings()))

    def test_generic_notification_keeps_the_initial_ring_during_a_handoff(self):
        self.pane('%1', 1, 'Unrecognised preliminary screen')
        self.notification(message='Permission required')
        self.check()
        self.pane('%1', 1, MENU)
        self.check()
        self.assertEqual('screen', self.prompts()[0]['source'])
        self.assertEqual(1, len(self.rings()))

    def test_generic_notification_does_not_ack_distinct_prompt(self):
        self.pane('%1', 1, 'Unrecognised preliminary screen')
        self.notification(message='Permission required')
        self.check()
        self.run_watch('ack', SESS)
        self.pane('%1', 1, MENU)
        self.check()
        self.assertEqual(2, len(self.rings()))

    def test_notification_to_uncaptured_hook_requires_exact_command(self):
        self.pane('%1', 1, 'An initial screen without a known layout')
        self.notification()
        self.check()
        (self.panes / '%1.txt').unlink()
        self.worker_perm()
        self.check()
        self.assertEqual('hook', self.prompts()[0]['source'])
        self.assertEqual(1, len(self.rings()))

    def test_capture_carry_stays_only_with_the_original_pane(self):
        self.pane('%1', 1, MENU)
        self.check()
        (self.panes / '%1.txt').unlink()
        partial = self.board()
        self.assertEqual('screen', self.prompts(partial)[0]['source'])
        scan = next(r for r in partial['maintenance']['rows'] if r['condition'] == 'PANE-SCAN-PARTIAL')
        self.assertEqual((1, 0), (scan['listed'], scan['captured']))
        self.assertGreaterEqual(scan['oldest_uncaptured_s'], 0)
        del self.rows_by_pane['%1']
        self.pane('%2', 1, IDLE)
        self.assertEqual([], self.prompts())
        self.check()
        cache = json.loads((self.cache / 'state.json').read_text())
        self.assertNotIn('%1', cache['pane_prompts'])
        self.assertNotIn('%1', cache['pane_capture_at'])

    def test_redaction_on_board_notification_and_cache_and_project_is_read_only(self):
        value = 'demo-value-which-must-not-leak'
        self.pane('%1', 1, 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx token=\n' + value +
                  '\n**literal**\n ❯ 1. Yes\n   2. No\n', width=44)
        self.pane('%2', 2, 'Unmatched form')
        self.pane('%3', 3, 'Waiting for an undisplayed notification')
        self.notification(pane=3, pid='%3')
        def hash_dev():
            return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        old = hash_dev()
        self.check()
        self.check()
        rows = self.prompts()
        self.assertEqual({'screen', 'unknown-screen'}, {r['source'] for r in rows})
        self.assertIn('**literal**', json.dumps(rows))
        for surface in (json.dumps(rows), self.sink.read_text(), (self.cache / 'state.json').read_text()):
            self.assertNotIn(value, surface)
        self.assertEqual(old, hash_dev())

    def isolated_prompt_table(self):
        kit = self.home / 'kit'
        (kit / 'bin').mkdir(parents=True)
        (kit / 'config').mkdir()
        shutil.copy(self.bin, kit / 'bin/forge-watch')
        shutil.copy(TOOLKIT / 'bin/forge-cc-hook', kit / 'bin/forge-cc-hook')
        shutil.copytree(TOOLKIT / 'lib', kit / 'lib')
        self.bin = kit / 'bin/forge-watch'
        return kit / 'config/prompt-screens.yml'

    def test_unverified_corpus_keeps_hook_row_on_replacement_and_after_two_idle_checks(self):
        local = self.isolated_prompt_table()
        local.write_text((TOOLKIT / 'config/prompt-screens.yml').read_text().replace(
            'retirement_corpus_verified: true', 'retirement_corpus_verified: false'))
        record = self.worker_perm()
        self.pane('%1', 1, MENU)
        self.check()
        self.pane('%1', 1, MENU.replace('preview', 'changed'))
        self.check()
        self.assertEqual('hook+screen', self.prompts()[0]['source'])
        self.pane('%1', 1, IDLE)
        self.check()
        self.check()
        board = self.board()
        self.assertEqual('hook', self.prompts(board)[0]['source'])
        self.assertEqual([], board['meta']['retired_records'])
        self.assertTrue(record.exists())
        self.record(f'wstop.{SESS}.p1.json', pane=1, event='stop', age=1)
        self.assertEqual([], self.prompts())

    def test_missing_table_and_bad_pattern_produce_same_fixed_warning(self):
        local = self.isolated_prompt_table()
        self.pane('%1', 1, MENU)
        self.check()
        self.check()
        missing = self.board()
        self.assertIsNone(missing['meta']['prompt_classifier']['path'])
        self.assertEqual('unknown-screen', self.prompts(missing)[0]['source'])
        local.write_text((TOOLKIT / 'config/prompt-screens.yml').read_text().replace('  composer:', '  ignored:') +
                         "\n  composer: '['\n")
        bad = self.board()
        self.assertEqual(str(local), bad['meta']['prompt_classifier']['path'])
        self.assertEqual('screen', self.prompts(bad)[0]['source'])
        warn = lambda b: [r['msg'] for r in b['maintenance']['rows']
                          if r['condition'] == 'PROMPT-CLASSIFIER-DEGRADED']
        self.assertEqual(1, len(warn(bad)))
        self.assertEqual(warn(missing), warn(bad))
        original = (TOOLKIT / 'config/prompt-screens.yml').read_text()
        local.write_text(original.replace('(?P<n>', '(?:'))
        self.assertEqual(warn(bad), warn(self.board()))

    def test_esc_pair_board_retires_while_exact_bridge_probe_still_matches(self):
        self.force_retirement_corpus_verified()
        self.pane('%1', 1, MENU)
        file = self.worker_perm(delivery_id='delivery-test', session_incarnation='101',
                                physical_code_root=str(self.root), root_identity='root-test',
                                slug='proof', stage='coding', prompt_sha256='f' * 64, capability_class='workspace')
        self.check()
        self.pane('%1', 1, IDLE)
        self.check()
        self.check()
        self.assertEqual([], self.prompts())
        bridge = (TOOLKIT / 'bin/forge-bridge').read_text()
        probe = re.search(r'^import datetime,glob,json,os,sys\n.*?(?=^PY$)', bridge, re.M | re.S)
        self.assertIsNotNone(probe)
        authority = dict(delivery_id='delivery-test', session_incarnation='101',
                         physical_code_root=str(self.root), root_identity='root-test',
                         stage='coding', prompt_sha256='f' * 64, opened_at=iso(-120), expires_at=iso(120))
        result = subprocess.check_output([sys.executable, '-c', probe.group(), str(self.att), SESS, '1', 'proof', 'coding'],
                                         env={**self.env, 'FORGE_ACTIVE_DELIVERY': json.dumps(authority)}, text=True)
        self.assertTrue(file.exists())
        self.assertEqual('delivery-test', json.loads(result)['delivery_id'])
        self.assertIn('STATUS: needs_permission', bridge)

if __name__ == '__main__':
    unittest.main()
