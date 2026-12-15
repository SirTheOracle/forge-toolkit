"""Exercise pretty CLI and SwiftBar rendering using the actual board contract."""
import json
from pathlib import Path
import subprocess
import unittest
import test_prompt_board as board_fixture
from test_prompt_board import MENU, TOOLKIT

class Surfaces(unittest.TestCase):
    def test_projected_board_and_legacy_swiftbar_output(self):
        fixture = board_fixture.PromptBoard()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.pane('%1', 1, MENU)
        fixture.pane('%2', 2, MENU, window=1)
        fixture.worker_perm(delivery_id='proof-delivery', slug='demo', stage='coding')
        fixture.check()
        board = fixture.board()
        rows = fixture.prompts(board)
        self.assertEqual(2, len(rows))
        for row in rows:
            self.assertTrue({'pane', 'window', 'pane_id', 'source', 'prompt_text', 'prompt_sig', 'kind'} <= row.keys())
        cli = fixture.run_watch('status', '--pretty')
        self.assertIn('[hook+screen]', cli)
        self.assertIn('w1.p2', cli)
        self.assertIn('tmux attach -t', cli)

        fake = fixture.home / 'forge-stub'
        payload = fixture.home / 'board.json'
        fake.write_text('#!/bin/sh\ncat "$FORGE_TEST_BOARD"\n')
        fake.chmod(0o755)
        env = {**fixture.env, 'FORGE_BIN': str(fake), 'FORGE_TEST_BOARD': str(payload)}
        render = lambda: subprocess.check_output(['bash', str(TOOLKIT / 'swiftbar/forge-board.5s.sh')], env=env, text=True)
        payload.write_text(json.dumps(board))
        self.assertIn('demo/coding · forge-prompt-proof p1 · Run preview command', render())
        self.assertIn('forge-prompt-proof w1.p2 · Run preview command', render())

        payload.write_text(json.dumps({'hot': [
            {'condition': 'NEEDS-PERMISSION', 'session': 'forge-older'},
            {'condition': 'NEEDS-PERMISSION', 'session': 'forge-older', 'slug': 'demo', 'stage': 'coding'},
        ]}))
        self.assertIn('! NEEDS-PERMISSION · forge-older | color=red', render())
        self.assertIn('! NEEDS-PERMISSION · demo/coding | color=red', render())

if __name__ == '__main__':
    unittest.main()
