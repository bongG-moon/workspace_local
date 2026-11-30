"""Archive boundary and byte-preservation contracts for the isolated r5 source."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "scripts/test-lab/click-diagnostic-r5"
spec = importlib.util.spec_from_file_location("diagnostic_prepare", SOURCE / "prepare.py")
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


class DiagnosticSourceReleaseTests(unittest.TestCase):
    def archive(self, root, name="README.md", commit=prepare.BASE, link=False):
        path = root / "base.tar"
        with tarfile.open(path, "w", format=tarfile.PAX_FORMAT, pax_headers={"comment": commit}) as archive:
            member = tarfile.TarInfo(name)
            if link:
                member.type = tarfile.SYMTYPE
                member.linkname = "../outside"
                archive.addfile(member)
            else:
                data = b"\xef\xbb\xbfexact source\r\n"
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
        return path

    def test_pinned_archive_keeps_source_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = self.archive(Path(directory))
            self.assertEqual(prepare.base_files(ROOT, archive), {"README.md": b"\xef\xbb\xbfexact source\r\n"})

    def test_rejects_wrong_base_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = self.archive(Path(directory), commit="0" * 40)
            with self.assertRaisesRegex(ValueError, "pinned commit"):
                prepare.base_files(ROOT, archive)

    def test_rejects_archive_path_traversal(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = self.archive(Path(directory), name="../outside.txt")
            with self.assertRaisesRegex(ValueError, "Unsafe archive"):
                prepare.base_files(ROOT, archive)

    def test_rejects_archive_links(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = self.archive(Path(directory), link=True)
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                prepare.base_files(ROOT, archive)

    def test_existing_directory_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "keep.txt"
            marker.write_bytes(b"existing user content")
            with self.assertRaisesRegex(ValueError, "already exists"):
                prepare.prepare(Path(directory))
            self.assertEqual(marker.read_bytes(), b"existing user content")

    def test_committed_overlay_matches_validated_byte_manifest(self):
        manifest = json.loads((SOURCE / "source-manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["baseCommit"], prepare.BASE)
        self.assertEqual(manifest["edition"], "click-diagnostic-5")
        files = {path.relative_to(SOURCE / "overlay").as_posix() for path in (SOURCE / "overlay").rglob("*") if path.is_file()}
        self.assertEqual(files, {row["path"] for row in manifest["changes"]})
        for row in manifest["changes"]:
            with self.subTest(path=row["path"]):
                data = (SOURCE / "overlay" / row["path"]).read_bytes()
                self.assertEqual(len(data), row["bytes"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), row["diagnosticSha256"])


if __name__ == "__main__":
    unittest.main()
