"""Tests for the advisory public-tree hygiene gate (no real credentials)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import check_public_tree as gate  # noqa: E402


class TempDirMixin:
    @contextlib.contextmanager
    def make_temp(self):
        preferred = os.environ.get("REVOICE_TEST_TMP")
        base = Path(preferred) if preferred else Path(__file__).resolve().parents[1] / ".test-tmp"
        base.mkdir(parents=True, exist_ok=True)
        root = base / ("case-" + uuid.uuid4().hex)
        root.mkdir()
        try:
            yield root
        finally:
            shutil.rmtree(root, ignore_errors=True)


class FilenameAndSizeTests(TempDirMixin, unittest.TestCase):
    def test_clean_tree_and_public_template_pass(self):
        with self.make_temp() as root:
            (root / "README.md").write_text("hello\n", encoding="utf-8")
            (root / ".env.example").write_text("REVOICE_MODE=example\n", encoding="utf-8")
            (root / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
            findings, scanned = gate.scan(root, gate.ScanSettings(), tracked_only=False)
            self.assertEqual((findings, scanned), ([], 3))

    def test_sensitive_names_and_public_exceptions(self):
        names = [".env", ".env.production", ".npmrc", "credentials.json", "service-account-prod.json", "certificate.pem", "ssh.key"]
        for name in names:
            with self.subTest(name=name):
                rules = [f.rule for f in gate.filename_findings(name)]
                self.assertEqual(rules, ["sensitive-filename"])
        for name in [".env.example", ".env.sample", ".env.template", "public-cert.txt"]:
            with self.subTest(name=name):
                self.assertEqual(gate.filename_findings(name), [])

    def test_generated_directories_and_files(self):
        rules = [f.rule for f in gate.filename_findings("app/__pycache__/x.pyc")]
        self.assertEqual(rules, ["generated-directory", "generated-file"])
        for rel in ["dist/app.js", "node_modules/pkg/index.js", "debug.log", "data.sqlite3", "Thumbs.db", ".coverage"]:
            with self.subTest(rel=rel):
                self.assertEqual([f.rule for f in gate.filename_findings(rel)], ["generated-file" if "/" not in rel else "generated-directory"])

    def test_limit_is_inclusive_and_oversize_is_flagged_without_reading_tokens(self):
        with self.make_temp() as root:
            (root / "exact.txt").write_bytes(b"a" * 10)
            (root / "large.txt").write_bytes(b"a" * 11)
            settings = gate.ScanSettings(max_bytes=11)
            self.assertEqual(gate.scan(root, settings, tracked_only=False)[0], [])
            findings, _ = gate.scan(root, gate.ScanSettings(max_bytes=9), tracked_only=False)
            self.assertEqual([(f.rule, f.path) for f in findings], [("oversized-file", "exact.txt"), ("oversized-file", "large.txt")])
            self.assertIn("11", findings[1].message)


class TokenShapeTests(TempDirMixin, unittest.TestCase):
    def samples(self):
        # All values are assembled at runtime and are non-functional test shapes.
        return {
            "github-token-classic": "gh" + "p_" + "A" * 36,
            "github-token-fine": "github_" + "pat_" + "B" * 40,
            "openai-style-key": "s" + "k-" + "C" * 24,
            "aws-access-key-id": "AK" + "IA" + "D" * 16,
            "slack-token": "xo" + "x" + "b-" + "1" * 16,
            "gitlab-token": "gl" + "pat-" + "E" * 24,
            "private-key-block": "-----BEGIN RSA " + "PRIV" + "ATE KEY-----\nMIIfakeonly\n-----END RSA PRIVATE KEY-----",
        }

    def test_each_common_shape_is_reported_by_name(self):
        detector_for = {
            "github-token-classic": "github-token",
            "github-token-fine": "github-token",
            "openai-style-key": "openai-style-key",
            "aws-access-key-id": "aws-access-key-id",
            "slack-token": "slack-token",
            "gitlab-token": "gitlab-token",
            "private-key-block": "private-key-block",
        }
        for sample_name, sample in self.samples().items():
            with self.subTest(sample=sample_name):
                findings = gate.token_findings("fixture.txt", ("lead\n" + sample + "\ntail").encode("utf-8"))
                self.assertEqual(len(findings), 1)
                self.assertEqual(findings[0].rule, "possible-secret")
                self.assertEqual(findings[0].line, 2)
                self.assertIn(detector_for[sample_name], findings[0].message)
                self.assertNotIn(sample, findings[0].message)

    def test_binary_and_ordinary_text_do_not_match(self):
        self.assertEqual(gate.token_findings("x.bin", b"\x00" + self.samples()["openai-style-key"].encode()), [])
        ordinary = "description: task-12345678901234567890 is not a credential; API key is read from keyring."
        self.assertEqual(gate.token_findings("notes.txt", ordinary.encode()), [])

    def test_cli_and_json_never_echo_matched_values(self):
        with self.make_temp() as root:
            sample = self.samples()["github-token-classic"]
            (root / "leak.txt").write_text("prefix " + sample + " suffix\n", encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = gate.main(["--root", str(root), "--all-files"])
            text = out.getvalue() + err.getvalue()
            self.assertEqual(code, 1)
            self.assertIn("[possible-secret] leak.txt:1", text)
            self.assertNotIn(sample, text)
            self.assertNotIn("prefix ", text)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = gate.main(["--root", str(root), "--all-files", "--json"])
            doc = json.loads(out.getvalue())
            self.assertEqual(code, 1)
            self.assertFalse(doc["ok"])
            self.assertEqual(doc["files_scanned"], 1)
            self.assertEqual(doc["findings"][0]["rule"], "possible-secret")
            self.assertNotIn(sample, out.getvalue())

    def test_explicit_allow_suppresses_only_named_path(self):
        with self.make_temp() as root:
            sample = self.samples()["openai-style-key"]
            (root / "fixture.txt").write_text(sample, encoding="utf-8")
            (root / "other.txt").write_text(sample, encoding="utf-8")
            settings = gate.ScanSettings(allowed_paths=frozenset({"fixture.txt"}))
            findings, scanned = gate.scan(root, settings, tracked_only=False)
            self.assertEqual(scanned, 2)
            self.assertEqual([f.path for f in findings], ["other.txt"])
            with self.assertRaises(gate.ScanError):
                gate.normalize_allowed(["../outside"])


class EnumerationCliTests(TempDirMixin, unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gate.main(argv)
        return code, out.getvalue(), err.getvalue()

    @unittest.skipUnless(shutil.which("git"), "git executable is required for tracked-file mode")
    def test_tracked_mode_ignores_untracked_generated_file(self):
        with self.make_temp() as root:
            (root / ".gitignore").write_text("*.log\n", encoding="utf-8")
            (root / "app.py").write_text("print('ok')\n", encoding="utf-8")
            (root / "local.log").write_text("untracked locally\n", encoding="utf-8")
            self.assertEqual(subprocess.run(["git", "-C", str(root), "init", "-q"], capture_output=True, check=False).returncode, 0)
            add = subprocess.run(["git", "-C", str(root), "add", ".gitignore", "app.py"], capture_output=True, check=False)
            self.assertEqual(add.returncode, 0, add.stderr.decode(errors="replace"))
            code, out, err = self.run_cli(["--root", str(root), "--json"])
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(out)["files_scanned"], 2)
            # Even an explicitly forced tracked artifact is still caught.
            subprocess.run(["git", "-C", str(root), "add", "-f", "local.log"], capture_output=True, check=True)
            code, out, _ = self.run_cli(["--root", str(root), "--json"])
            self.assertEqual(code, 1)
            self.assertEqual([x["rule"] for x in json.loads(out)["findings"]], ["generated-file"])
            code, out, _ = self.run_cli(["--root", str(root), "--json"])
            self.assertEqual(code, 1)
            code, out, _ = self.run_cli(["--root", str(root), "--allow", "local.log", "--json"])
            self.assertEqual(code, 0)

    def test_nontracked_plain_folder_requires_all_files_flag(self):
        with self.make_temp() as root:
            (root / "ok.txt").write_text("ok", encoding="utf-8")
            code, _, err = self.run_cli(["--root", str(root)])
            self.assertEqual(code, 2)
            self.assertIn("--all-files", err)
            code, out, err = self.run_cli(["--root", str(root), "--all-files", "--json"])
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(json.loads(out), {"ok": True, "files_scanned": 1, "findings": []})

    def test_bad_root_and_negative_limit_return_two(self):
        with self.make_temp() as root:
            code, _, err = self.run_cli(["--root", str(root / "absent"), "--all-files"])
            self.assertEqual(code, 2)
            self.assertIn("扫描错误", err)
            code, _, err = self.run_cli(["--root", str(root), "--all-files", "--max-bytes", "-1"])
            self.assertEqual(code, 2)
            self.assertIn("不能为负数", err)


if __name__ == "__main__":
    unittest.main()
