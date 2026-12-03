"""The Codex host adapter must teach that a yielded exec_command is still running."""

from pathlib import Path
import unittest

TREE = Path(__file__).resolve().parents[2]
ADAPTER = TREE / "skills/forge-orchestrator/references/codex.md"


class CodexAdapterYield(unittest.TestCase):
    def test_yield_guidance_forbids_resend_and_force(self):
        text = ADAPTER.read_text()
        section = text[text.index("## Shell Commands Outlive The Yield"):text.index("## Children")]
        for needle in ("yield_time_ms", "120000", "still running", "Never re-issue a `send`",
                       "`--force`", "DUPLICATE_SEND", "first successful send"):
            self.assertIn(needle, section)


if __name__ == "__main__":
    unittest.main()
