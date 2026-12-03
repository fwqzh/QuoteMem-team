"""Windows authority-directory dispatch without weakening QuoteMem ACL checks."""

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from quotemem_team import heavenbase


def package(name):
    module = types.ModuleType(name)
    module.__path__ = []
    return module


def runtime_namespace():
    engine = object()
    runtime = types.SimpleNamespace(
        workspace=types.SimpleNamespace(backends={"main": types.SimpleNamespace(
            db=types.SimpleNamespace(engine=engine))}),
        close=lambda: None,
    )
    module = types.ModuleType("quotemem.store.hb_runtime")
    module.open_runtime = lambda root, workspace: runtime
    return module


class WindowsAuthorityDirectoryTest(unittest.TestCase):
    def modules(self, ensure):
        platform_files = types.ModuleType("quotemem.core.platform_files")
        platform_files.ensure_private_directory = ensure
        return {
            "quotemem": package("quotemem"),
            "quotemem.core": package("quotemem.core"),
            "quotemem.core.platform_files": platform_files,
            "quotemem.store": package("quotemem.store"),
            "quotemem.store.hb_runtime": runtime_namespace(),
        }

    def test_windows_dispatches_to_native_private_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "authority"
            root.mkdir()
            calls = []
            with patch.dict(sys.modules, self.modules(lambda path: calls.append(path))), \
                    patch.object(heavenbase, "os", types.SimpleNamespace(name="nt")):
                authority = heavenbase.HeavenBaseAuthority(root)
                self.assertIsNotNone(authority._engine)
                authority.close()
            self.assertEqual(calls, [root.resolve()])
            self.assertEqual((root / heavenbase.MARKER).read_text(encoding="utf-8"), heavenbase.FORMAT)

    def test_windows_creates_missing_parents_but_only_hardens_the_leaf(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "nested" / "deeper" / "authority"
            calls = []

            def ensure(path):
                calls.append(path)
                path.mkdir()

            with patch.dict(sys.modules, self.modules(ensure)), \
                    patch.object(heavenbase, "os", types.SimpleNamespace(name="nt")):
                authority = heavenbase.HeavenBaseAuthority(root)
                self.assertIsNotNone(authority._engine)
                authority.close()
            self.assertEqual(calls, [root.resolve()])
            self.assertTrue(root.parent.is_dir())
            self.assertEqual((root / heavenbase.MARKER).read_text(encoding="utf-8"), heavenbase.FORMAT)

    def test_windows_acl_failure_is_not_swallowed_or_repaired(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "authority"
            root.mkdir()

            def refuse(path):
                raise PermissionError("private DACL check failed")

            with patch.dict(sys.modules, self.modules(refuse)), \
                    patch.object(heavenbase, "os", types.SimpleNamespace(name="nt")):
                with self.assertRaises(PermissionError):
                    heavenbase.HeavenBaseAuthority(root)
            self.assertFalse((root / heavenbase.MARKER).exists())

    @unittest.skipUnless(heavenbase.os.name != "nt", "POSIX mode assertion")
    def test_posix_keeps_private_directory_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "authority"
            modules = {"quotemem.store.hb_runtime": runtime_namespace()}
            with patch.dict(sys.modules, modules):
                authority = heavenbase.HeavenBaseAuthority(root)
                authority.close()
            self.assertEqual(root.stat().st_mode & 0o777, 0o700)
            self.assertEqual((root / heavenbase.MARKER).read_text(encoding="utf-8"), heavenbase.FORMAT)


if __name__ == "__main__":
    unittest.main()
