"""Registration behavior with project, local and user settings isolated from the host."""
import json
import unittest
import test_prompt_board as board_fixture

class HookRegistration(unittest.TestCase):
    def test_effective_settings_and_stable_warning(self):
        fixture = board_fixture.PromptBoard()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.pane('%0', 0, '›', cli='codex', provider='codex')
        fixture.pane('%1', 1, '›', cli='codex', worker='codex-a')
        warnings = lambda: [r for r in fixture.board()['hot'] if r['condition'] == 'HOOKS-UNREGISTERED']
        missing = warnings()
        self.assertEqual(1, len(missing))
        self.assertIn('PermissionRequest, Notification', missing[0]['msg'])
        fixture.pane('%1', 1, '❯')
        self.assertEqual(missing, warnings())
        (fixture.panes / '%1.txt').unlink()
        self.assertEqual(missing, warnings())
        user = fixture.home / '.claude/settings.json'
        local = fixture.root / '.claude/settings.local.json'
        user.parent.mkdir()
        local.parent.mkdir()
        hook = [{'hooks': [{'type': 'command', 'command': 'forge-cc-hook'}]}]
        user.write_text(json.dumps({'hooks': {'Notification': hook}}))
        local.write_text(json.dumps({'hooks': {'PermissionRequest': hook}}))
        self.assertEqual([], warnings())
        user.write_text(json.dumps({'hooks': {'Notification': hook}, 'disableAllHooks': True}))
        self.assertIn('PermissionRequest, Notification', warnings()[0]['msg'])
        user.write_text('{broken')
        self.assertIn('cannot verify', warnings()[0]['msg'])
        self.assertIn(str(user), warnings()[0]['msg'])
        fixture.sessions('')
        self.assertEqual([], warnings())

if __name__ == '__main__':
    unittest.main()
