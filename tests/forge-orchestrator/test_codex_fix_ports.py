"""Simulated prospective rendering of G10 Codex assets.

The protected native-children run is a separate live gate.
"""
import copy
from pathlib import Path
import re
import tempfile
import unittest

from test_routing_decide import ASSETS, TREE, assets

STAGES = {
    "fix-investigate": ("adversarial-investigate", "diagnosis.md"),
    "fix-plan": ("adversarial-fix-plan", "fix-plan.md"),
    "fix-plan-revise": ("adversarial-fix-plan", "fix-plan.md"),
}


class CodexFixPorts(unittest.TestCase):
    def test_provider_assets_preserve_contract_and_render(self):
        import json
        import shutil
        for stage, (skill, deliverable) in STAGES.items():
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temporary:
                shadow = Path(temporary).resolve()
                shutil.copytree(TREE / "config", shadow / "config")
                shutil.copytree(TREE / "prompts", shadow / "prompts")
                shutil.copytree(TREE / "digests", shadow / "digests")
                shutil.copytree(TREE / "codex-skills" / skill, shadow / "codex-skills" / skill)
                spec = copy.deepcopy(ASSETS)
                stage_spec = spec["stages"][stage]
                stage_spec["providers"] = sorted(set(stage_spec["providers"]) | {"codex"})
                manifest = shadow / "config/orchestrator-assets.json"
                manifest.write_text(json.dumps(spec))
                selected = Path(assets.route(stage, "codex-a", tree=shadow,
                                             skill_root=shadow / "codex-skills"))
                source = selected.read_text()
                self.assertIn(deliverable, source)
                self.assertIn('fork_turns: "none"', source)
                for tool in ("spawn_agent", "followup_task", "wait_agent"):
                    self.assertIn(tool, source)
                self.assertTrue(any(path.endswith("/" + deliverable) for path in stage_spec["artifacts"]))
                for link in re.findall(r"`((?:agents|references)/[^\s`]+\.md)`", source):
                    self.assertTrue((selected.parent / link).is_file(), link)
                prompt_file = shadow / "prompts" / (stage + ".txt")
                preview = assets.template(prompt_file, shadow / "prompts", spec).replace("{worker_skill}", str(selected))
                self.assertIn(str(selected), preview)
                self.assertNotIn("{worker_skill}", preview)
                self.assertEqual(assets.capability_lane(stage, "codex-a", "contain", tree=shadow)["lane"], "codex")

    def test_native_port_keeps_downstream_formats(self):
        formats = {
            "adversarial-investigate": ("diagnosis-format.md", "investigation-format.md"),
            "adversarial-fix-plan": ("fix-plan-final-format.md", "fix-plan-format.md"),
        }
        for skill, filenames in formats.items():
            for filename in filenames:
                common = Path(skill) / "references" / filename
                self.assertEqual((TREE / "skills" / common).read_bytes(),
                                 (TREE / "codex-skills" / common).read_bytes())
