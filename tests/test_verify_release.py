"""Tests for the dependency-free, read-only release file verifier."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import unittest
import uuid
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import verify_release as vr  # noqa: E402


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TempDirMixin:
    @contextlib.contextmanager
    def make_temp(self):
        preferred = os.environ.get("REVOICE_TEST_TMP")
        # Use an ordinary workspace/temp directory rather than tempfile.mkdtemp:
        # the restrictive ACL on the latter is denied by some Windows sandboxes.
        base = Path(preferred) if preferred else Path(__file__).resolve().parents[1] / ".test-tmp"
        base.mkdir(parents=True, exist_ok=True)
        root = base / ("case-" + uuid.uuid4().hex)
        root.mkdir()
        try:
            yield str(root)
        finally:
            shutil.rmtree(root, ignore_errors=True)


class ParseManifestTests(unittest.TestCase):
    def test_valid_formats_bom_crlf_and_binary_marker(self):
        a, b, c = b"alpha", b"beta", b"gamma"
        text = "\ufeff%s  a.txt\r\n%s *b.bin\r\n\r\n%s\tfile with spaces.dat\r\n" % (
            sha(a).upper(), sha(b), sha(c)
        )
        entries = vr.parse_manifest(text)
        self.assertEqual([e.name for e in entries], ["a.txt", "b.bin", "file with spaces.dat"])
        self.assertEqual([e.expected_sha256 for e in entries], [sha(a), sha(b), sha(c)])

    def test_empty_or_blank_is_rejected(self):
        for text in ("", "\n\r\n   \t"):
            with self.subTest(text=repr(text)), self.assertRaises(vr.ManifestError):
                vr.parse_manifest(text)

    def test_malformed_lines_are_not_skipped(self):
        good = "%s  good.bin" % sha(b"ok")
        cases = [
            "not-a-hash  a.bin",
            sha(b"ok") + " one-space.bin",
            sha(b"ok") + "  ",
            "g" * 64 + "  a.bin",
            good + "\n" + "garbage line",
            good + "\n" + "f" * 63 + "  short.bin",
        ]
        for text in cases:
            with self.subTest(text=text[-30:]), self.assertRaises(vr.ManifestError):
                vr.parse_manifest(text)

    def test_path_escape_names_are_rejected(self):
        for name in ("../outside.bin", r"..\outside.bin", "sub/file.bin", r"sub\file.bin", ".", ".."):
            with self.subTest(name=name), self.assertRaises(vr.ManifestError):
                vr.parse_manifest(sha(b"x") + "  " + name)

    def test_duplicate_names_are_rejected(self):
        row = sha(b"x") + "  same.bin"
        with self.assertRaisesRegex(vr.ManifestError, "重复"):
            vr.parse_manifest(row + "\n" + row + "\n")


class VerifyFilesTests(TempDirMixin, unittest.TestCase):
    def test_ok_mismatch_missing_and_unreadable_directory(self):
        with self.make_temp() as tmp:
            root = Path(tmp)
            (root / "ok.bin").write_bytes(b"release bytes")
            (root / "bad.bin").write_bytes(b"tampered")
            (root / "not-a-file").mkdir()
            entries = [
                vr.ManifestEntry("ok.bin", sha(b"release bytes")),
                vr.ManifestEntry("bad.bin", sha(b"release bytes")),
                vr.ManifestEntry("absent.bin", sha(b"x")),
                vr.ManifestEntry("not-a-file", sha(b"x")),
            ]
            results = vr.verify_files(root, entries)
            self.assertEqual([r.status for r in results], ["ok", "mismatch", "missing", "unreadable"])
            self.assertEqual(results[1].actual_sha256, sha(b"tampered"))
            self.assertIsNone(results[2].actual_sha256)

    def test_read_error_is_reported_without_crashing(self):
        with self.make_temp() as tmp:
            root = Path(tmp)
            (root / "locked.bin").write_bytes(b"x")
            entry = vr.ManifestEntry("locked.bin", sha(b"x"))
            original = vr.sha256_file
            try:
                def deny(_):
                    raise PermissionError(13, "Permission denied")
                vr.sha256_file = deny
                result = vr.verify_one(root, entry)
            finally:
                vr.sha256_file = original
            self.assertEqual(result.status, "unreadable")
            self.assertIn("denied", result.detail.lower())

    def test_streaming_across_chunk_boundary_and_read_only(self):
        with self.make_temp() as tmp:
            root = Path(tmp)
            payload = (b"0123456789abcdef" * ((vr.HASH_CHUNK_BYTES // 16) + 17))
            target = root / "larger.bin"
            target.write_bytes(payload)
            before_files = sorted(p.name for p in root.iterdir())
            before_stat = target.stat()
            result = vr.verify_one(root, vr.ManifestEntry(target.name, sha(payload)))
            self.assertEqual(result.status, "ok")
            self.assertEqual(sorted(p.name for p in root.iterdir()), before_files)
            self.assertEqual(target.stat().st_size, before_stat.st_size)
            self.assertEqual(target.stat().st_mtime_ns, before_stat.st_mtime_ns)


class CliTests(TempDirMixin, unittest.TestCase):
    def make_download(self, root: Path):
        (root / "good.bin").write_bytes(b"good release")
        (root / "other.bin").write_bytes(b"other release")
        manifest = (
            sha(b"good release") + "  good.bin\n"
            + sha(b"other release") + "  other.bin\n"
        )
        (root / "SHA256SUMS.txt").write_text(manifest, encoding="utf-8")
        return manifest

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = vr.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_cli_all_ok_and_json(self):
        with self.make_temp() as tmp:
            root = Path(tmp)
            self.make_download(root)
            code, out, err = self.run_cli(["--dir", str(root)])
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(out.count("[OK]"), 2)
            self.assertIn("ok=2", out)
            code, out, err = self.run_cli(["--dir", str(root), "--json"])
            doc = json.loads(out)
            self.assertEqual((code, err), (0, ""))
            self.assertTrue(doc["ok"])
            self.assertEqual([r["status"] for r in doc["results"]], ["ok", "ok"])

    def test_mismatch_and_missing_return_one(self):
        with self.make_temp() as tmp:
            root = Path(tmp)
            self.make_download(root)
            (root / "good.bin").write_bytes(b"tampered private-looking contents")
            code, out, _ = self.run_cli(["--dir", str(root), "--file", "good.bin"])
            self.assertEqual(code, 1)
            self.assertIn("[MISMATCH]", out)
            self.assertNotIn("private-looking contents", out)
            (root / "good.bin").unlink()
            code, out, _ = self.run_cli(["--dir", str(root), "--file", "good.bin"])
            self.assertEqual(code, 1)
            self.assertIn("[MISSING]", out)

    def test_subset_does_not_require_unselected_files(self):
        with self.make_temp() as tmp:
            root = Path(tmp)
            self.make_download(root)
            (root / "other.bin").unlink()
            code, out, err = self.run_cli(["--dir", str(root), "--file", "good.bin", "--json"])
            doc = json.loads(out)
            self.assertEqual((code, err), (0, ""))
            self.assertEqual([r["name"] for r in doc["results"]], ["good.bin"])
            # Selecting the same name twice still reads the file once.
            code, out, err = self.run_cli(["--dir", str(root), "--file", "good.bin", "--file", "good.bin", "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(len(json.loads(out)["results"]), 1)

    def test_invalid_manifest_unknown_file_empty_and_bad_directory_return_two(self):
        with self.make_temp() as tmp:
            root = Path(tmp)
            self.make_download(root)
            code, _, err = self.run_cli(["--dir", str(root), "--file", "not-in-manifest.bin"])
            self.assertEqual(code, 2)
            self.assertIn("清单错误", err)
            code, _, err = self.run_cli(["--dir", str(root / "no-such-dir")])
            self.assertEqual(code, 2)
            (root / "SHA256SUMS.txt").write_text("\n\n", encoding="utf-8")
            code, _, err = self.run_cli(["--dir", str(root)])
            self.assertEqual(code, 2)
            self.assertIn("为空", err)
            (root / "SHA256SUMS.txt").write_text("bad secret-value-should-not-appear\n", encoding="utf-8")
            code, out, err = self.run_cli(["--dir", str(root)])
            self.assertEqual(code, 2)
            self.assertNotIn("secret-value-should-not-appear", out + err)

    def test_external_manifest_path(self):
        with self.make_temp() as tmp:
            root = Path(tmp)
            downloads = root / "downloads"
            downloads.mkdir()
            (downloads / "only.bin").write_bytes(b"abc")
            manifest = root / "sums.txt"
            manifest.write_text(sha(b"abc") + " *only.bin\n", encoding="utf-8")
            code, out, err = self.run_cli(["--dir", str(downloads), "--manifest", str(manifest)])
            self.assertEqual((code, err), (0, ""))
            self.assertIn("[OK]", out)


if __name__ == "__main__":
    unittest.main()
