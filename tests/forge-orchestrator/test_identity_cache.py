"""Admission re-hashes only files whose inode metadata changed since a verified hash."""

import hashlib
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

TREE = Path(__file__).resolve().parents[2]
loader = importlib.machinery.SourceFileLoader("host_identity_cache", str(TREE / "bin/forge-orchestrator-host"))
spec = importlib.util.spec_from_loader(loader.name, loader)
host = importlib.util.module_from_spec(spec)
loader.exec_module(host)


class IdentityCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp()))
        self.store = self.tmp / "store"
        self.store.mkdir()
        self.file = self.tmp / "dep.bin"
        self.file.write_bytes(b"alpha-content")
        self.item = {"path": str(self.file), "sha256": hashlib.sha256(b"alpha-content").hexdigest()}
        self.cache = host.IdentityCache()
        self.cache.bind(self.store)
        patcher = mock.patch.object(host, "IDENTITY_CACHE", self.cache)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def hashes(self):
        return mock.patch.object(host, "file_sha256", wraps=host.file_sha256)

    def test_second_verification_skips_hashing(self):
        with self.hashes() as hashed:
            host.verify_file(self.item)
            host.verify_file(self.item)
        self.assertEqual(hashed.call_count, 1)

    def test_tokens_persist_across_processes(self):
        host.verify_file(self.item)
        self.cache.flush()
        fresh = host.IdentityCache()
        fresh.bind(self.store)
        with mock.patch.object(host, "IDENTITY_CACHE", fresh), self.hashes() as hashed:
            host.verify_file(self.item)
        self.assertEqual(hashed.call_count, 0)

    def test_same_size_rewrite_with_restored_mtime_is_rehashed_and_refused(self):
        host.verify_file(self.item)
        info = os.stat(self.file)
        self.file.write_bytes(b"omega-content")
        os.utime(self.file, ns=(info.st_atime_ns, info.st_mtime_ns))
        with self.assertRaises(host.Refusal):
            host.verify_file(self.item)

    def test_replacement_hardlink_and_symlink_are_not_trusted(self):
        host.verify_file(self.item)
        link = self.tmp / "extra-link"
        os.link(self.file, link)
        with self.hashes() as hashed, self.assertRaises(host.Refusal):
            host.verify_file(self.item)  # nlink changed: full read refuses the hard link
        self.assertEqual(hashed.call_count, 1)
        link.unlink()
        host.verify_file(self.item)
        real = self.tmp / "real"
        real.mkdir()
        moved = real / "dep.bin"
        os.rename(self.file, moved)
        alias = self.tmp / "alias"
        os.symlink(real, alias)
        item = {"path": str(alias / "dep.bin"), "sha256": self.item["sha256"]}
        self.assertFalse(self.cache.hit(item["path"], item["sha256"]))

    def test_changed_while_hashing_is_never_cached(self):
        real = host.file_sha256
        def racing(path):
            digest = real(path)
            os.chmod(path, 0o400)
            return digest
        with mock.patch.object(host, "file_sha256", racing):
            host.verify_file(self.item)
        self.assertEqual(self.cache.tokens, set())

    def test_flush_merges_with_other_module_copies(self):
        other_file = self.tmp / "other.bin"
        other_file.write_bytes(b"beta")
        other = host.IdentityCache()
        other.bind(self.store)
        host.verify_file(self.item)
        with mock.patch.object(host, "IDENTITY_CACHE", other):
            host.verify_file({"path": str(other_file), "sha256": hashlib.sha256(b"beta").hexdigest()})
        other.flush()
        self.cache.flush()
        merged = host.IdentityCache()
        merged.bind(self.store)
        self.assertEqual(len(merged.tokens), 2)

    def test_unwritable_store_and_corrupt_cache_only_cost_a_rehash(self):
        (self.store / host.IdentityCache.NAME).write_text('{"schema": "forge-identity-cache/1", "tokens": ["zz"]}')
        cache = host.IdentityCache()
        cache.bind(self.store)
        self.assertEqual(cache.tokens, set())
        os.chmod(self.store, 0o500)
        try:
            with mock.patch.object(host, "IDENTITY_CACHE", cache):
                host.verify_file(self.item)
            cache.flush()
        finally:
            os.chmod(self.store, 0o700)

    def test_kind_projections_bypass_the_cache(self):
        with mock.patch.object(host, "file_identity", return_value={"path": "/x", "sha256": "a" * 64, "kind": "k"}) as ident:
            host.verify_file({"path": "/x", "sha256": "a" * 64, "kind": "k"})
            host.verify_file({"path": "/x", "sha256": "a" * 64, "kind": "k"})
        self.assertEqual(ident.call_count, 2)


    def test_missing_input_names_the_full_path(self):
        gone = {"path": str(self.tmp / "Caskroom" / "0.171.0" / "codex"), "sha256": "a" * 64}
        with self.assertRaises(host.Refusal) as caught:
            host.verify_file(gone)
        self.assertEqual(caught.exception.code, "INPUT_MISSING")
        self.assertIn(gone["path"], str(caught.exception))


class BrokerSharesTokens(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp()))
        self.store = self.tmp / "orchestrator"
        self.package = self.store / "candidates" / ("c" * 64) / "package"
        self.package.mkdir(parents=True)
        self.file = self.package / "dep.bin"
        self.file.write_bytes(b"payload")
        self.item = {"path": str(self.file), "sha256": hashlib.sha256(b"payload").hexdigest()}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_broker_accepts_host_tokens_and_rehashes_on_change(self):
        cache = host.IdentityCache()
        cache.bind(self.store)
        with mock.patch.object(host, "IDENTITY_CACHE", cache):
            host.verify_file(self.item)
        cache.flush()
        tokens = host.broker.verified_identities(self.package / "package.json")
        self.assertTrue(host.broker.identity_verified(tokens, self.item))
        self.file.write_bytes(b"PAYLOAD")
        self.assertFalse(host.broker.identity_verified(tokens, self.item))

    def test_broker_ignores_cache_outside_a_protected_package(self):
        (self.tmp / "identity-cache-v1.json").write_text('{"schema": "forge-identity-cache/1", "tokens": []}')
        self.assertEqual(host.broker.verified_identities(self.tmp / "x" / "package.json"), set())
        (self.store / "identity-cache-v1.json").write_text('{"schema": "other", "tokens": ["' + "a" * 32 + '"]}')
        self.assertEqual(host.broker.verified_identities(self.package / "package.json"), set())

    def test_broker_verification_skips_reading_verified_files(self):
        source = (TREE / "bin/forge-broker").read_text()
        loop = source[source.index("verified = verified_identities(package)"):][:600]
        self.assertIn("not identity_verified(verified, item)", loop)
        self.assertIn("sha(path.read_bytes()) != item[\"sha256\"]", loop)

    def test_parent_resolution_is_memoized(self):
        cache = host.IdentityCache()
        cache.bind(self.store)
        with mock.patch.object(host, "IDENTITY_CACHE", cache):
            host.verify_file(self.item)
            with mock.patch.object(host.os.path, "realpath", wraps=os.path.realpath) as real:
                for _ in range(5):
                    host.verify_file(self.item)
        self.assertLessEqual(real.call_count, 1)


if __name__ == "__main__":
    unittest.main()
