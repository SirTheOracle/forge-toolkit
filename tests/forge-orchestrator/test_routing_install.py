from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('forge_install', ROOT / 'lib/forge_install.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class RoutingInstall(unittest.TestCase):
    def test_retire_shipped_copy_but_preserve_modified_and_custom(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / 'prompts').mkdir()
            (root / 'digests').mkdir()
            receipt = root / 'install-ownership.json'
            shipped = root / 'prompts/coding-fix.txt'
            modified = root / 'digests/coding-fix.txt'
            custom = root / 'prompts/custom.txt'
            shared = root / 'prompts/_operator_constraints.txt'
            for target in (shipped, modified, custom, shared):
                target.write_bytes(target.name.encode())
            installer.RETIRED['prompts/coding-fix.txt'].add(hashlib.sha256(shipped.read_bytes()).hexdigest())
            output = io.StringIO()
            with redirect_stdout(output):
                installer.manage('retire', 'prompts/coding-fix.txt', shipped, receipt)
                installer.manage('retire', 'digests/coding-fix.txt', modified, receipt)
            self.assertFalse(shipped.exists())
            self.assertIn('RETIRED_MODIFIED', output.getvalue())
            for target in (modified, custom, shared):
                self.assertEqual(target.read_bytes(), target.name.encode())

    def test_refresh_requires_ownership_and_preserves_modified_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            receipt = root / 'install-ownership.json'
            source, target = root / 'source', root / 'target'
            source.write_text('v1')
            installer.manage('copy', source, target, receipt)
            source.write_text('v2')
            installer.manage('refresh', source, target, receipt)
            self.assertEqual(target.read_text(), 'v2')
            target.write_text('local customization')
            installer.manage('refresh', source, target, receipt)
            self.assertEqual(target.read_text(), 'local customization')


if __name__ == '__main__':
    unittest.main()
