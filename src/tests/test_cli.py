# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Unit tests for CLI numeric bounds validation and _discover_pairs."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from reapmd import cli


class TestCliNumericValidation(unittest.TestCase):
    def setUp(self) -> None:
        self.parser = cli.build_parser(workspace_root=Path("/nonexistent-reapmd-test-root"))

    def _expect_parse_error(self, argv: list[str]) -> str:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as ctx:
                self.parser.parse_args(argv)
        self.assertEqual(ctx.exception.code, 2)
        return stderr.getvalue()

    def test_valid_boundary_values_convert_and_benchmark(self) -> None:
        for subcmd in ("convert", "benchmark"):
            args = self.parser.parse_args(
                [subcmd, "--input", "in.pdf", "--dpi", "72", "--chunk-size", "1", "--batch-size", "1", "--workers", "0"]
            )
            self.assertEqual(args.dpi, 72)
            self.assertEqual(args.chunk_size, 1)
            self.assertEqual(args.batch_size, 1)
            self.assertEqual(args.workers, 0)

            args_hi = self.parser.parse_args([subcmd, "--input", "in.pdf", "--dpi", "600", "--workers", "4"])
            self.assertEqual(args_hi.dpi, 600)
            self.assertEqual(args_hi.workers, 4)

    def test_rejects_dpi_out_of_range(self) -> None:
        for bad in ("0", "71", "601", "-100", "abc"):
            msg = self._expect_parse_error(["convert", "--input", "in.pdf", "--dpi", bad])
            self.assertIn("--dpi", msg)

    def test_rejects_chunk_size_below_one(self) -> None:
        for bad in ("0", "-1"):
            msg = self._expect_parse_error(["convert", "--input", "in.pdf", "--chunk-size", bad])
            self.assertIn("--chunk-size", msg)

    def test_rejects_batch_size_below_one(self) -> None:
        for bad in ("0", "-5"):
            msg = self._expect_parse_error(["benchmark", "--input", "in.pdf", "--batch-size", bad])
            self.assertIn("--batch-size", msg)

    def test_rejects_negative_workers(self) -> None:
        msg = self._expect_parse_error(["convert", "--input", "in.pdf", "--workers", "-1"])
        self.assertIn("--workers", msg)


class TestDiscoverPairs(unittest.TestCase):
    def test_single_pdf_default_and_explicit_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            pdf = root / "doc.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")

            self.assertEqual(cli._discover_pairs(pdf, None), [(pdf, root / "doc.md")])
            self.assertEqual(cli._discover_pairs(pdf, root / "custom.md"), [(pdf, root / "custom.md")])
            self.assertEqual(cli._discover_pairs(pdf, root / "out"), [(pdf, root / "out" / "doc.md")])

    def test_directory_tree_skips_dotfiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            in_dir = root / "in"
            out_dir = root / "out"
            sub = in_dir / "nested"
            sub.mkdir(parents=True)
            p1 = in_dir / "a.pdf"
            p2 = sub / "b.pdf"
            hidden = in_dir / ".hidden.pdf"
            for p in (p1, p2, hidden):
                p.write_bytes(b"%PDF-1.4\n")

            pairs = cli._discover_pairs(in_dir, out_dir)
            self.assertEqual(pairs, [(p1, out_dir / "a.md"), (p2, out_dir / "nested" / "b.md")])

    def test_non_pdf_file_raises_value_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            txt = Path(tmp) / "note.txt"
            txt.write_text("hi", encoding="utf-8")
            with self.assertRaises(ValueError):
                cli._discover_pairs(txt, None)

    def test_missing_path_raises_file_not_found(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                cli._discover_pairs(Path(tmp) / "missing.pdf", None)


if __name__ == "__main__":
    unittest.main()
