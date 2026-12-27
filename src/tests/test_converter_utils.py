# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Unit tests for converter YAML escaping, hash checks, offline env guards, and debug logging."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

SRC_DIR = Path(__file__).resolve().parent.parent
CONVERTER_PATH = SRC_DIR / "reapmd" / "converter.py"


def _load_converter_module(env_overrides: dict[str, str] | None = None, force_stubs: bool = False):
    """Load reapmd.converter, using minimal temporary stubs when deps are absent or forced."""
    has_deps = (
        not force_stubs
        and importlib.util.find_spec("pypdfium2") is not None
        and importlib.util.find_spec("docling") is not None
    )
    if has_deps:
        if str(SRC_DIR) not in sys.path:
            sys.path.insert(0, str(SRC_DIR))
        env_ctx = mock.patch.dict(os.environ, env_overrides or {}, clear=False)
        with env_ctx:
            import reapmd.converter as real_converter

            return real_converter

    stub_modules: dict[str, types.ModuleType] = {}
    stub_modules["pypdfium2"] = types.ModuleType("pypdfium2")
    for mod_name in (
        "docling",
        "docling.datamodel",
        "docling.datamodel.base_models",
        "docling.datamodel.pipeline_options",
        "docling.document_converter",
    ):
        stub_modules[mod_name] = types.ModuleType(mod_name)
    stub_modules["docling.datamodel.base_models"].InputFormat = object
    po = stub_modules["docling.datamodel.pipeline_options"]
    for attr in (
        "AcceleratorDevice",
        "AcceleratorOptions",
        "PdfPipelineOptions",
        "RapidOcrOptions",
        "TableFormerMode",
    ):
        setattr(po, attr, object)
    dc = stub_modules["docling.document_converter"]
    dc.DocumentConverter = object
    dc.PdfFormatOption = object

    mod_name = "_reapmd_converter_test_mod"
    spec = importlib.util.spec_from_file_location(mod_name, CONVERTER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    stub_modules[mod_name] = mod

    env_ctx = mock.patch.dict(os.environ, env_overrides, clear=False) if env_overrides else contextlib.nullcontext()
    with mock.patch.dict(sys.modules, stub_modules), env_ctx:
        spec.loader.exec_module(mod)
    return mod


class TestConverterUtils(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.conv = _load_converter_module()

    def test_offline_env_guards_set_defaults_without_overriding(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            _load_converter_module(force_stubs=True)
            self.assertEqual(os.environ.get("HF_HUB_OFFLINE"), "1")
            self.assertEqual(os.environ.get("TRANSFORMERS_OFFLINE"), "1")
            self.assertEqual(os.environ.get("HF_DATASETS_OFFLINE"), "1")
            self.assertEqual(os.environ.get("DO_NOT_TRACK"), "1")

        with mock.patch.dict(os.environ, {"HF_HUB_OFFLINE": "0"}, clear=True):
            _load_converter_module(force_stubs=True)
            self.assertEqual(os.environ.get("HF_HUB_OFFLINE"), "0")
            self.assertEqual(os.environ.get("TRANSFORMERS_OFFLINE"), "1")

    def test_yaml_frontmatter_escapes_special_chars_and_preserves_utf8(self) -> None:
        pdf_name = 'dir\\part "A"\nB.pdf'
        sha = "a" * 64
        title = 'Buck "Pro" \\ ±5 °C'
        heading_two = 'Section "2": C:\\temp\\out\ttab'
        body_lines = [
            "<!-- Page 1 -->",
            f"# {title}",
            "Body text.",
            f"## {heading_two}",
            "More text.",
        ]
        md = self.conv._build_frontmatter_and_assemble(
            body_lines=body_lines,
            pdf_name=pdf_name,
            source_sha256=sha,
            pages=1,
            tables=0,
            formulas=0,
            figures=0,
            hf_removed=0,
            boilerplate_images_omitted=0,
            ocr_used=False,
            dpi=250,
            image_format="png",
        )
        self.assertIn(f"source_pdf: {json.dumps(pdf_name, ensure_ascii=False)}", md)
        self.assertIn(f'source_sha256: "{sha}"', md)
        self.assertIn(f'converter: "{self.conv.CONVERTER_VERSION}"', md)
        self.assertIn(f"title: {json.dumps(title, ensure_ascii=False)}", md)
        self.assertIn(f"title: {json.dumps(heading_two, ensure_ascii=False)}", md)
        self.assertIn("±5 °C", md)
        self.assertNotIn("\\u00b0", md)

        # Compatibility with _check_existing_md_hash()
        with tempfile.TemporaryDirectory() as tmp:
            out_md = Path(tmp) / "out.md"
            out_md.write_text(md, encoding="utf-8")
            self.assertTrue(self.conv._check_existing_md_hash(out_md, sha, 250, "png"))
            self.assertFalse(self.conv._check_existing_md_hash(out_md, "b" * 64, 250, "png"))
            self.assertFalse(self.conv._check_existing_md_hash(out_md, sha, 300, "png"))
            self.assertFalse(self.conv._check_existing_md_hash(out_md, sha, 250, "webp"))

    def test_yaml_frontmatter_newline_injection_blocked(self) -> None:
        sha = "c" * 64
        evil_name = 'ok.pdf"\ninjected: true\nfoo: "'
        md = self.conv._build_frontmatter_and_assemble(
            body_lines=["# Normal Heading"],
            pdf_name=evil_name,
            source_sha256=sha,
            pages=1,
            tables=0,
            formulas=0,
            figures=0,
            hf_removed=0,
            boilerplate_images_omitted=0,
            ocr_used=False,
            dpi=250,
            image_format="png",
        )
        fm = md.split("---\n", 2)[1]
        keys = [ln.split(":", 1)[0] for ln in fm.splitlines() if ln and not ln.startswith(" ")]
        self.assertNotIn("injected", keys)
        self.assertIn(json.dumps(evil_name, ensure_ascii=False), fm)

    def test_debug_log_respects_reapmd_debug_env(self) -> None:
        err = RuntimeError("boom")
        buf_quiet = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("REAPMD_DEBUG", None)
            with contextlib.redirect_stderr(buf_quiet):
                self.conv._debug_log("unit_test", err)
        self.assertEqual(buf_quiet.getvalue(), "")

        buf_dbg = io.StringIO()
        with mock.patch.dict(os.environ, {"REAPMD_DEBUG": "1"}, clear=False):
            with contextlib.redirect_stderr(buf_dbg):
                self.conv._debug_log("unit_test", err)
        self.assertIn("DEBUG [unit_test]: RuntimeError: boom", buf_dbg.getvalue())


if __name__ == "__main__":
    unittest.main()
