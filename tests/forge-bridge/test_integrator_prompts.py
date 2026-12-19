"""Exercise the shipped renderer without a pane, broker, or checkout writes."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
# Rendered from the original b82b6ec stage templates using G5's shared includes
# and the deterministic inputs below. G1 updates the shared constraint wording.
COLLAPSED_SHA256 = {
    "coding": "b1ef9c797e01cd713adc8fabc3e05e471ad7b12826742df2a1682e9efb3706cf",
    "qa-fix": "5b64f82a84a6808bfe237ca1a2c9cdfc6fdc6af277bdab63b6f77920bc054ef7",
    "fix-code": "71947ec347e9aaa7dcbf9f94a0af492729beefde6e01adfe1113d09c270eba1d",
}
REPORT_PATHS = {
    "coding": ".dev/proposals/fixture/coder-report.md",
    "qa-fix": ".dev/qa/fixture/qa-fix-report.md",
    "fix-code": ".dev/proposals/fixture/fix-coder-report.md",
}


class IntegratorPrompts(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.project = Path(sandbox.name).resolve()
        self.series = self.project / ".dev/proposals/fixture/author-series.yml"
        self.series.parent.mkdir(parents=True)
        (self.project / ".dev/forge-author").mkdir()
        source = (ROOT / "bin/forge-bridge").read_text()
        renderer = re.search(r"^_render_template\(\) \{\n.*?^\}\n", source, re.M | re.S)
        self.assertIsNotNone(renderer)
        self.shell = r"""
_render_preamble() { printf '%s\n' 'Preamble fixture'; }
_render_operator_constraints() { printf '%s\n' 'Constraints fixture'; }
_stage_assets() { printf '%s\n' '/fixture/worker/SKILL.md'; }
""" + renderer[0] + r"""
FORGE_PROMPTS_DIR="$1"
_render_template "$1/$2.txt" "fixture" "$2" "claude-sonnet" "1" "$3"
"""

    def render(self, stage):
        result = subprocess.run(
            ["bash", "-c", self.shell, "--", str(ROOT / "prompts"), stage, str(self.project)],
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        return result.stdout

    def test_collapsed_integrator_prompts_preserve_original_render(self):
        for status in (None, "landed"):
            if status:
                self.series.write_text(json.dumps({"status": status}))
            for stage, expected in COLLAPSED_SHA256.items():
                with self.subTest(status=status, stage=stage):
                    self.assertEqual(hashlib.sha256(self.render(stage)).hexdigest(), expected)

    def test_active_integrator_prompts_keep_reports_and_terminal_callbacks(self):
        for status in ("ready", "partial"):
            self.series.write_text(json.dumps({"status": status}))
            for stage, path in REPORT_PATHS.items():
                with self.subTest(status=status, stage=stage):
                    rendered = self.render(stage).decode()
                    self.assertIn("forge-bridge author-landing apply --slug fixture", rendered)
                    self.assertIn("Use exactly one\nforge-git-request commit", rendered)
                    self.assertIn("Forge-Integration-Delta", rendered)
                    self.assertIn(path, rendered)
                    self.assertIn("CONFIDENCE: HIGH/MEDIUM/LOW", rendered)
                    self.assertIn("BLOCKING_ITEMS: N", rendered)
                    self.assertIn("NOT_COVERED: ", rendered)
                    callback = (
                        f"~/bin/forge-bridge callback --slug fixture --stage {stage} "
                        "--worker claude-sonnet --status "
                    )
                    self.assertIn(callback + "DONE --quiet", rendered)
                    self.assertIn(callback + "BLOCKED --quiet", rendered)
                    self.assertIn(f'--message "see {path}"', rendered)
                    self.assertIn("Do NOT type /clear yourself", rendered)
                    self.assertNotIn("<<<", rendered)
                    if stage == "qa-fix":
                        self.assertIn(".dev/qa/fixture/issues.md", rendered)
                    else:
                        step = "coding" if stage == "coding" else "fix"
                        self.assertIn(f"initiative task set --slug fixture --step {step}", rendered)
                        self.assertIn(f"initiative task done --slug fixture --step {step}", rendered)
                    self.assertNotIn("apply changes →", rendered)
                    self.assertNotIn("execute the plan's Changes section as exact diffs", rendered)
                    self.assertNotIn("Commit each commit group", rendered)


if __name__ == "__main__":
    unittest.main()