# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""CLI smoke tests and optional offline Docling integration/idempotency test."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent
CLI_SCRIPT = SRC_DIR / "reapmd" / "cli.py"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from reapmd import __version__
from reapmd.runtime import check_models_complete, find_docling_models, find_docling_python, find_proprietary_fonts


def _make_minimal_pdf(path: Path, text: str) -> None:
    """Create a valid single-page PDF using only the Python standard library."""
    stream = f"BT /F1 14 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1")
            + stream
            + b"\nendstream\nendobj\n"
        ),
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("latin-1")
    )
    path.write_bytes(bytes(buf))


class TestCliSmoke(unittest.TestCase):
    def test_version_flag(self) -> None:
        res = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "--version"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(__version__, res.stdout)

    def test_help_flag(self) -> None:
        res = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "--help"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        for cmd in ("check-offline", "setup", "convert", "benchmark"):
            self.assertIn(cmd, res.stdout)

    def test_check_offline_json_contract(self) -> None:
        res = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "check-offline"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertIn(res.returncode, (0, 1), res.stderr)
        payload = json.loads(res.stdout)
        expected_keys = {
            "offline_ready",
            "docling_python",
            "models_dir",
            "models_complete",
            "missing_models",
            "compliance_clean",
            "proprietary_fonts_detected",
        }
        self.assertEqual(set(payload.keys()), expected_keys)
        self.assertEqual(res.returncode, 0 if payload["offline_ready"] else 1)

    def test_convert_dry_run_and_pass2_idempotency(self) -> None:
        docling_py = find_docling_python()
        models_dir = find_docling_models()
        models_ok, _ = check_models_complete(models_dir, py_exe=docling_py)
        clean = len(find_proprietary_fonts(models_dir)) == 0
        if not (docling_py and models_ok and clean):
            self.skipTest("Offline Docling runtime/models not available in this environment")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf = root / "sample.pdf"
            out_md = root / "sample.md"
            _make_minimal_pdf(pdf, "Hello reapmd offline smoke test")

            dry = subprocess.run(
                [sys.executable, str(CLI_SCRIPT), "convert", "--input", str(pdf), "--output", str(out_md), "--dry-run"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertIn("PLAN ", dry.stdout)
            self.assertFalse(out_md.exists())

            pass1 = subprocess.run(
                [
                    sys.executable,
                    str(CLI_SCRIPT),
                    "convert",
                    "--input",
                    str(pdf),
                    "--output",
                    str(out_md),
                    "--device",
                    "cpu",
                    "--workers",
                    "1",
                ],
                capture_output=True,
                text=True,
                timeout=180,
            )
            self.assertEqual(pass1.returncode, 0, pass1.stderr)
            summary1 = json.loads(pass1.stdout)
            self.assertEqual(summary1["converted"], 1)
            self.assertEqual(summary1["failed"], 0)
            self.assertTrue(out_md.is_file())
            self.assertTrue(out_md.read_text(encoding="utf-8").startswith("---\n"))

            pass2 = subprocess.run(
                [
                    sys.executable,
                    str(CLI_SCRIPT),
                    "convert",
                    "--input",
                    str(pdf),
                    "--output",
                    str(out_md),
                    "--device",
                    "cpu",
                    "--workers",
                    "1",
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(pass2.returncode, 0, pass2.stderr)
            summary2 = json.loads(pass2.stdout)
            self.assertEqual(summary2["skipped_unchanged"], 1)
            self.assertEqual(summary2["total_bytes_written"], 0)
            self.assertEqual(summary2["total_write_ops"], 0)


if __name__ == "__main__":
    unittest.main()
