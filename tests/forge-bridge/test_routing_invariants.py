import hashlib
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


class RoutingInvariants(unittest.TestCase):
    def test_baseline_grants_resets_and_supersede(self):
        bridge = (ROOT / 'bin/forge-bridge').read_text()
        broker = (ROOT / 'bin/forge-broker').read_text()
        config = json.loads((ROOT / 'config/codex-forge-runtime.json').read_text())
        self.assertEqual(config['contain_codex_capabilities'], ['workspace', 'materialized-review'])
        self.assertEqual(config['enforce_codex_capabilities'], ['workspace', 'materialized-review', 'commit'])
        self.assertEqual(config['publish_codex_capabilities'], ['workspace', 'materialized-review', 'commit', 'publish-pr-review'])
        self.assertEqual(config['always_reviewed_host_capabilities'], ['live-qa', 'dependency-install', 'browser', 'network'])
        self.assertFalse(config['codex']['private_codex_home_default'])
        self.assertEqual(broker.count('"unattended_ready": False'), 1)
        self.assertIn('FORGE_WORKER_MIN_HEADROOM="${FORGE_WORKER_MIN_HEADROOM:-75}"', bridge)
        self.assertIn('FORGE_CONTEXT_ALERT_HEADROOM="${FORGE_CONTEXT_ALERT_HEADROOM:-25}"', bridge)
        resets = re.findall(r'^\s*(?:if +!? *)?_reset_worker_locked [^\n]+$', bridge, re.M)
        self.assertEqual(len(resets), 5)
        self.assertEqual(sum('supersede "$slug" "$_sup_ts"' in line for line in resets), 1)
        start = bridge.index('    # --supersede destructive close')
        end = bridge.index("    # P0-4: supersede's replacement prompt", start)
        self.assertEqual(hashlib.sha256(bridge[start:end].encode()).hexdigest(),
                         '52c07392cce7bcef5e6e4e8678e75709aac47be61cacfdc7a8fc5253f793bf44')


if __name__ == '__main__':
    unittest.main()
