"""Watcher screen unit and real-corpus gates. Run directly with Python 3."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'lib'))
from forge_panes import redactor
from forge_prompt_screen import WITHHELD, _logical_lines, detect

CORPUS = ROOT / 'tests/forge-watch/fixtures/prompt-screens'
RUNTIME = ROOT / 'config/idle-prompts.yml'
SCAN_TABLE = ROOT / 'config/prompt-screens.yml'
BRIDGE = ROOT / 'bin/forge-bridge'
SKIP_REAL = '--skip-live-corpus' in sys.argv
if SKIP_REAL:
    sys.argv.remove('--skip-live-corpus')


def tables():
    """Compile the fixture tables independently of the watcher's file selection."""
    config = yaml.safe_load(SCAN_TABLE.read_text())
    assert config.pop('schema') == 'forge-prompt-screens/1'
    runtime = yaml.safe_load(RUNTIME.read_text())
    compiled = {}
    for family in ('claude', 'codex'):
        rules = config[family]
        baseline = next(
            entry for entry in runtime.values()
            if isinstance(entry, dict) and entry.get('family') == family
        )
        compiled[family] = {'cursor': rules['cursor']}
        for key in ('option_line', 'composer', 'approval_prompt',
                    'active_work_marker', 'idle_prompt_anchor'):
            value = rules.get(key, baseline.get(key))
            if value:
                compiled[family][key] = re.compile(value, re.M)
        compiled[family]['unnumbered'] = [
            re.compile(value, re.M) for value in rules['unnumbered'] if value
        ]
    return compiled


class TestDetector(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = tables()
        cls.redact = staticmethod(redactor())
        assert cls.redact is not None

    def screen(self, text, family='claude', width=100, height=25):
        return detect(text, height, width, family, self.tables, self.redact)

    def test_structural_menu_uses_whole_screen_and_any_cursor(self):
        for family, cursor in [('claude', '❯'), ('codex', '›')]:
            for selected in range(1, 4):
                with self.subTest(family=family, selected=selected):
                    screen = ['Select a fixture model']
                    screen.extend(
                        f'{cursor if idx == selected else " "} {idx}. Option {idx}'
                        for idx in range(1, 4)
                    )
                    screen.extend([' ', 'Esc back'] * 8)
                    self.assertEqual(self.screen('\n'.join(screen), family).state, 'prompt')

    def test_lowest_menu_with_three_wraps(self):
        text = ('› 1. Old prompt\n  2. Old confirmation\n\n'
                '  1. Fresh choice\n   alpha\n   beta\n   gamma\n'
                '› 2. Latest option')
        result = self.screen(text, 'codex')
        self.assertEqual(result.state, 'prompt')
        self.assertIn('Latest option', result.excerpt)
        # The earlier title may appear in the excerpt, but the last dialog owns its identity.
        self.assertNotEqual(result.prompt_sig, self.screen(text.split('\n\n')[0], 'codex').prompt_sig)

    def test_idle_composer_clears_finished_or_scrolled_prompt(self):
        old = 'Do you want to allow this command to run?\n› 1. Allow\n  2. No\n'
        screen = old + 'The command was denied. Would you like another?\n› '
        self.assertEqual(self.screen(screen, 'codex').state, 'idle')
        self.assertEqual(self.screen(screen, 'codex', height=2).state, 'idle')
        self.assertEqual(self.screen('Do you need a summary?\n ❯ ', 'claude').state, 'idle')
        self.assertEqual(self.screen('❯ 1. Echoed question\n  2. Echoed option\n ❯\xa0',
                                     'claude').state, 'idle')
        self.assertNotEqual(self.screen('  gpt-5 · default', 'codex').state, 'idle')

    def test_echoed_prior_turn_does_not_mask_a_later_dialog(self):
        # F-001 regression: an echoed copy of the user's previous turn uses the same
        # cursor glyph as a live composer. When a genuinely blocking, unrecognised
        # dialog sits below it with blank space in between, the echo must not be
        # read as a live idle composer and swallow the real dialog.
        for family, cursor in [('claude', '❯'), ('codex', '›')]:
            with self.subTest(family=family):
                buggy = (f'{cursor} prior turn\n\nresponse\n\n'
                         'unrecognised dialog line\nmore dialog text')
                self.assertEqual(self.screen(buggy, family).state, 'unknown')
                # Control: the identical trailing dialog with no prior turn above it
                # was never affected by this bug and must still be 'unknown'.
                clean = 'unrecognised dialog line\nmore dialog text'
                self.assertEqual(self.screen(clean, family).state, 'unknown')
                # Control: a real composer at the true bottom, immediately followed
                # by its own border/footer chrome with no blank gap, stays idle.
                legit = f'{cursor} prior turn\n\nresponse\n\n{cursor} \n{"─" * 20}\n footer'
                self.assertEqual(self.screen(legit, family).state, 'idle')

    def test_wrapped_echoed_prior_turn_does_not_mask_a_later_dialog(self):
        # F-006 regression: the F-001 fix only treated a composer match as idle
        # when the row right below it was non-blank, reasoning that only real
        # border/footer chrome sits there with no blank gap. An echoed prior-turn
        # line long enough to wrap is just as non-blank on its own continuation
        # row — ordinary prose glued below the glyph row with the same zero gap —
        # so that heuristic alone reopened the identical false-negative via a
        # different, equally ordinary precondition (any message long enough to
        # wrap at the pane's width). This is boundary-sensitive by nature (per
        # F-001 and F-006 both), so it's parametrized over how many continuation
        # rows the wrap produces and how sparse the trailing dialog is.
        for family, cursor in [('claude', '❯'), ('codex', '›')]:
            for continuations in (1, 2, 3):
                for dialog_lines in (1, 2):
                    with self.subTest(family=family, continuations=continuations,
                                       dialog_lines=dialog_lines):
                        echo = [f'{cursor} prior turn start, wrapped across rows']
                        echo += [f'continuation row {i} of the same echoed prose'
                                 for i in range(continuations)]
                        dialog = [f'unrecognised dialog line {i}' for i in range(dialog_lines)]
                        buggy = '\n'.join(echo) + '\n\nresponse\n\n' + '\n'.join(dialog)
                        self.assertEqual(self.screen(buggy, family).state, 'unknown')
            with self.subTest(family=family, control='unwrapped-composer-still-idle'):
                # Control: the original, unwrapped F-001 scenario (single-row echo,
                # real border/footer chrome right after a genuine idle composer)
                # is untouched by this stricter check.
                legit = f'{cursor} prior turn\n\nresponse\n\n{cursor} \n{"─" * 20}\n footer'
                self.assertEqual(self.screen(legit, family).state, 'idle')

    def test_scrubbed_idle_capture_widths(self):
        baselines = {
            "codex-idle-0177-p3.txt": [92, 0, 89, 90, 80, 0, 0, 26, 0, 93, 32],
            "codex-idle-0177-p4.txt": [0, 28, 82, 0, 0, 0, 0, 0, 0, 0, 0, 26, 0, 80, 47, 32],
        }
        for name, widths in baselines.items():
            with self.subTest(file=name):
                screen = (CORPUS / name).read_text()
                self.assertEqual([len(line) for line in screen.splitlines()], widths)
                self.assertEqual(self.screen(screen, "codex").state, "idle")

    def test_codex_0177_idle_footer_is_idle_but_not_a_mask(self):
        # ppv-idle-codex-false-positive: Codex 0.177 puts a blank row, a plain-text
        # status line and the "? for shortcuts" footer under the idle composer, with
        # no box-drawing border. Real captures from idle forgeB panes must be idle.
        # A freshly launched forge pane also ends the footer with a startup-warning hint.
        for name in ('codex-idle-0177-p3.txt', 'codex-idle-0177-p4.txt',
                     'codex-idle-0177-warning-w120.txt',
                     'codex-idle-0177-warning-postturn-w60.txt'):
            screen = (CORPUS / name).read_text()
            for height in (25, 40, 50):
                with self.subTest(file=name, height=height):
                    self.assertEqual(self.screen(screen, 'codex', height=height).state, 'idle')
        footer = ('  GPT-6.2-Sol high fast · Context 83% left · ~/project\n'
                  '  ← for agents · ? for shortcuts')
        for family, cursor in [('claude', '❯'), ('codex', '›')]:
            with self.subTest(family=family, case='wrapped-echo-over-dialog'):
                # F-006 must hold: a wrapped echo over a dialog whose last row is
                # not the footer is still unknown.
                buggy = (f'{cursor} prior turn start\ncontinuation row\n\nresponse\n\n'
                         'unrecognised dialog line\nmore dialog text')
                self.assertEqual(self.screen(buggy, family).state, 'unknown')
            with self.subTest(family=family, case='echo-response-then-footer'):
                # An echo separated from a footer-shaped tail by a response paragraph
                # is not the composer's own chrome.
                buggy = f'{cursor} prior turn\n\nresponse\n\n{footer}'
                self.assertEqual(self.screen(buggy, family).state, 'unknown')
            with self.subTest(family=family, case='too-many-rows-before-footer'):
                # Ends in the real footer, so only the 4-row cap can reject it.
                buggy = (f'{cursor} prior turn\n\n' + '\n'.join(
                    f'dialog row {i}' for i in range(5)) + '\n  ← for agents · ? for shortcuts')
                self.assertEqual(self.screen(buggy, family).state, 'unknown')
            with self.subTest(family=family, case='synthetic-idle'):
                self.assertEqual(self.screen(f'{cursor} Ask\n\n{footer}', family).state, 'idle')
            with self.subTest(family=family, case='synthetic-idle-warning-suffix'):
                warned = f'{footer}      ⚠ 2 warnings · f2 to view'
                self.assertEqual(self.screen(f'{cursor} Ask\n\n{warned}', family).state, 'idle')
            with self.subTest(family=family, case='footer-then-other-text'):
                # Only the literal warning hint may follow the footer.
                tailed = f'{footer}   Approve edit? (y/n)'
                self.assertEqual(self.screen(f'{cursor} Ask\n\n{tailed}', family).state,
                                 'unknown')

    def test_unstamped_precedence_and_work_marker(self):
        text = '✻ Working… (12s)\nSelect a model\n  1. First\n› 2. Second'
        self.assertEqual(self.screen(text, None).state, 'prompt')
        self.assertEqual(self.screen('• Working (12s)', 'codex').state, 'busy')
        self.assertEqual(self.screen('› 1. First\n  2. Second\n• Working (12s)', 'codex').state, 'busy')
        self.assertEqual(detect(text, 25, 100, 'codex', {}, self.redact).state, 'unknown')

    def test_signature_rewrap_cursor_scrollback_and_command(self):
        title = 'A' * 180 + ' **command** print the fixture action'
        option_1 = ['  1. Yes, confirm and continue']
        option_2 = ['  2. No, ask me again']
        wide = ['Old title banner', title, *option_1, *option_2]
        wide[-2] = '❯' + wide[-2][1:]
        wrapped = [title[:84], title[84:168], title[168:], *option_1, *option_2]
        wrapped[-1] = '❯' + wrapped[-1][1:]
        a = self.screen('\n'.join(wide), width=200)
        b = self.screen('\n'.join(wrapped), width=84)
        c = self.screen('\n'.join(wrapped).replace('fixture', 'another'), width=84)
        self.assertEqual(a.state, 'prompt')
        self.assertEqual(a.prompt_sig, b.prompt_sig)
        self.assertNotEqual(b.prompt_sig, c.prompt_sig)

    def test_redact_wrapped_keys_and_clip_last_option(self):
        for first, second in [('token=', 'FAKE_FIXTURE_VALUE'), ('sk-Fixtur', 'eTailNotAKey')]:
            with self.subTest(first=first):
                screen = 'Approval **title**\n' + ('a' * (34 - len(first))) + ' ' + first
                screen += '\n   ' + second + '\n ❯ 1. Yes\n   2. No'
                result = self.screen(screen, width=36)
                self.assertIn('«redacted»', result.excerpt)
                self.assertIn('**title**', result.excerpt)
                self.assertNotIn(second, result.excerpt)
        long = ' ❯ 1. Yes\n   2. No, ' + 'a' * 500
        result = self.screen(long)
        self.assertLessEqual(len(result.excerpt), 240)
        self.assertTrue(result.excerpt.startswith('2. No,'))
        self.assertEqual(
            detect(long, 25, 100, 'claude', self.tables, None).excerpt, WITHHELD,
        )

    def test_unnumbered_unknown_and_excluded_composer(self):
        for family, cursor in [('claude', '❯'), ('codex', '›')]:
            with self.subTest(family=family):
                self.assertEqual(self.screen('Press Enter to continue', family).state, 'unnumbered')
                self.assertEqual(self.screen('Proceed with the change? [y/N]', family).state, 'unnumbered')
                self.assertEqual(self.screen('Provide the required deployment value', family).state, 'unknown')
                self.assertEqual(self.screen(f'What value?\n{cursor}', family).state, 'idle')

    def test_v3_rules_textually_match_bridge(self):
        expression = r"(?m)^strip_rules = \[\n(?:[^\n]*\n)*?^\]"
        expected = re.findall(expression, BRIDGE.read_text())
        actual = re.findall(expression, (ROOT / 'lib/forge_prompt_screen.py').read_text())
        self.assertTrue(expected)
        self.assertEqual(actual, [expected[0]])
        self.assertTrue(all(rules == expected[0] for rules in expected))

    def test_bridge_prompting_is_displayed(self):
        codex_fixture = ROOT / 'tests/forge-watch/fixtures/codex-approval-prompts.json'
        examples = [('codex', row['text']) for row in json.loads(codex_fixture.read_text())['cases']]
        examples += [
            ('claude', 'Run the test command?\n ❯ 1. Yes\n   2. No'),
            ('codex', (ROOT / 'tests/forge-bridge/fixtures/startup-screens/'
                       'codex-update-synthetic.txt').read_text()),
        ]
        if not SKIP_REAL:
            examples += [
                (case['family'], '\n'.join((CORPUS / case['file']).read_text().splitlines()[-case['height']:]))
                for case in self.cases() if case['expect'] != 'exited'
            ]
        positives = set()
        with tempfile.TemporaryDirectory(prefix='forge-screen-parity-') as temp:
            fixture = Path(temp) / 'pane.txt'
            for family, screen in examples:
                fixture.write_text(screen)
                kind = 'claude-opus' if family == 'claude' else 'codex-a'
                output = subprocess.run(
                    [str(BRIDGE), 'pane-state', '--session', 'ppv-unit', '--pane', '1',
                     '--kind', kind],
                    env={**os.environ, 'FORGE_HEALTH_FIXTURE': str(fixture),
                         'FORGE_IDLE_PROMPTS_FILE': str(RUNTIME)},
                    check=True, capture_output=True, text=True, timeout=10,
                ).stdout.strip()
                if output == 'prompting':
                    positives.add(family)
                    self.assertIn(
                        self.screen(screen, family, height=max(25, len(screen.splitlines()))).state,
                        ('prompt', 'unnumbered'),
                    )
        self.assertEqual(positives, {'claude', 'codex'})

    def cases(self):
        return json.loads((CORPUS / 'cases.json').read_text())

    @unittest.skipIf(SKIP_REAL, 'captured in coding Commit 1')
    def test_corpus(self):
        cases = self.cases()
        self.assertTrue(cases)
        by_file = {row['file']: row for row in cases}
        self.assertEqual(len(by_file), len(cases))
        self.assertEqual(set(by_file), {path.name for path in CORPUS.glob('*.txt')})
        for family, positives in {
            'claude': ('trust', 'model-first', 'model-option2', 'model-last'),
            'codex': ('trust', 'hooks', 'model-first', 'model-option2', 'model-last'),
        }.items():
            for height in (11, 40):
                for shape in (*positives, 'idle', 'prose'):
                    filename = f'{family}-{shape}-{height}.txt'
                    self.assertIn(filename, by_file)
                    row = by_file[filename]
                    self.assertFalse(row['synthetic'], filename)
                    self.assertEqual((row['family'], row['height']), (family, height))
                    states = ('idle',) if shape in ('idle', 'prose') else ('prompt', 'unnumbered')
                    self.assertIn(row['expect'], states, filename)
            for shape in ('login', 'press-enter', 'form'):
                filename = f'{family}-{shape}-40.txt'
                self.assertIn(filename, by_file)
                self.assertEqual(by_file[filename]['family'], family)
                self.assertIn(by_file[filename]['expect'], ('unnumbered', 'unknown'))
                if by_file[filename]['expect'] == 'unknown':
                    self.assertTrue(by_file[filename]['persistent_row'])
        # claude-deny-inline-40.txt is excluded from this positive-prompt set by operator
        # ruling (ask-20261214T183634Z-b2760f): in the real CLI, declining inline returns
        # to the ordinary composer with only a contextual hint line, indistinguishable from
        # idle. It is asserted as idle below alongside the other idle-transcript fixtures.
        for name in ('claude-bash-40.txt',
                     'claude-ask-typesomething-40.txt', 'claude-mcp-40.txt',
                     'claude-tall-dialog-11.txt'):
            row = by_file[name]
            self.assertFalse(row['synthetic'], name)
            self.assertEqual((row['family'], row['height']), ('claude', int(name[-6:-4])))
            self.assertIn(row['expect'], ('prompt', 'unnumbered'), name)
        for name in ('claude-numbered-history-40.txt', 'codex-numbered-history-40.txt',
                     'answered-in-scrollback.txt', 'claude-deny-inline-40.txt'):
            row = by_file[name]
            self.assertFalse(row['synthetic'], name)
            self.assertEqual('idle', row['expect'], name)
        for name, expected in {
            'synthetic-usage-limit.txt': 'unknown', 'synthetic-pasted-busy.txt': 'busy',
            'synthetic-shell-exited.txt': 'exited', 'synthetic-wrapped-secret.txt': 'unknown',
            'claude-login-40.txt': 'unnumbered', 'codex-login-40.txt': 'unnumbered',
        }.items():
            row = by_file[name]
            self.assertTrue(row['synthetic'], name)
            self.assertEqual(expected, row['expect'], name)
            self.assertEqual(expected == 'unknown', row['persistent_row'], name)
        for case in cases:
            with self.subTest(file=case['file']):
                self.assertGreater(case['height'], 0)
                self.assertGreater(case['width'], 0)
                self.assertIn(case['family'], ('claude', 'codex'))
                self.assertIsInstance(case['synthetic'], bool)
                self.assertIsInstance(case['persistent_row'], bool)
                screen = (CORPUS / case['file']).read_text()
                if case['file'] == 'synthetic-wrapped-secret.txt':
                    self.assertTrue(case['synthetic'])
                    self.assertIn('FAKE_FIXTURE_VALUE', screen)
                else:
                    self.assertEqual(screen, self.redact(screen))
                    logical = _logical_lines(screen.splitlines(), case['width'])
                    self.assertEqual(logical, [self.redact(line) for line in logical])
                if case['expect'] == 'exited':
                    # Shell foreground is a process verdict in the watcher integration.
                    continue
                result = self.screen(screen, case['family'], case['width'], case['height'])
                self.assertEqual(result.state, case['expect'])
                if case['persistent_row']:
                    self.assertEqual(result.state, 'unknown')
                    self.assertTrue(result.excerpt)


if __name__ == '__main__':
    unittest.main()
