# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Unit tests for runtime.py proprietary font detection and model completeness checks."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from reapmd import runtime


class TestRuntimeChecks(unittest.TestCase):
    def test_detect_repo_root_finds_checkout(self) -> None:
        repo_root = runtime.detect_repo_root(SRC_DIR / "reapmd" / "runtime.py")
        self.assertIsNotNone(repo_root)
        assert repo_root is not None
        self.assertTrue((repo_root / "pyproject.toml").is_file())
        self.assertTrue((repo_root / "SKILL.md").is_file())

    def test_find_proprietary_fonts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            rapid = models / "RapidOcr"
            (rapid / "fonts").mkdir(parents=True)
            self.assertEqual(runtime.find_proprietary_fonts(None), [])
            self.assertEqual(runtime.find_proprietary_fonts(models), [])

            (rapid / "fonts" / "FZYTK.TTF").write_bytes(b"font")
            (rapid / "other.otf").write_bytes(b"font")
            (rapid / "ok.onnx").write_bytes(b"model")
            found = runtime.find_proprietary_fonts(models)
            self.assertEqual(found, ["RapidOcr/fonts/FZYTK.TTF", "RapidOcr/other.otf"])

    def test_check_models_complete_missing_dir(self) -> None:
        ok, missing = runtime.check_models_complete(None)
        self.assertFalse(ok)
        self.assertEqual(missing, list(runtime.REQUIRED_MODEL_SUBDIRS))

    def test_check_models_complete_with_fallback_rapidocr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            for rel in (
                "docling-project--docling-layout-heron/model.safetensors",
                "docling-project--docling-models/model_artifacts/tableformer/accurate/tableformer_accurate.safetensors",
                "docling-project--CodeFormulaV2/model.safetensors",
                "docling-project--DocumentFigureClassifier-v2.0/model.safetensors",
                "RapidOcr/det.onnx",
                "RapidOcr/cls.onnx",
                "RapidOcr/rec.onnx",
            ):
                p = models / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"x")

            ok, missing = runtime.check_models_complete(models, py_exe=None)
            self.assertTrue(ok)
            self.assertEqual(missing, [])

            # Empty checkpoint file must fail completeness check
            (models / "RapidOcr" / "rec.onnx").write_bytes(b"")
            ok2, missing2 = runtime.check_models_complete(models, py_exe=None)
            self.assertFalse(ok2)
            self.assertIn("RapidOcr/*rec*", missing2)

    def test_check_models_complete_accepts_tableformer_pt_alternative(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            for rel in (
                "docling-project--docling-layout-heron/model.safetensors",
                "docling-project--docling-models/model_artifacts/tableformer/accurate/tableformer_accurate.pt",
                "docling-project--CodeFormulaV2/model.safetensors",
                "docling-project--DocumentFigureClassifier-v2.0/model.safetensors",
                "RapidOcr/det.onnx",
                "RapidOcr/cls.onnx",
                "RapidOcr/rec.onnx",
            ):
                p = models / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"x")

            ok, missing = runtime.check_models_complete(models, py_exe=None)
            self.assertTrue(ok)
            self.assertEqual(missing, [])

    def test_find_figure_classifier_dir_supports_v2_5_and_prefers_newer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            models = Path(tmp) / "models"
            for rel in (
                "docling-project--docling-layout-heron/model.safetensors",
                "docling-project--docling-models/model_artifacts/tableformer/accurate/tableformer_accurate.safetensors",
                "docling-project--CodeFormulaV2/model.safetensors",
                "docling-project--DocumentFigureClassifier-v2.5/model.safetensors",
                "RapidOcr/det.onnx",
                "RapidOcr/cls.onnx",
                "RapidOcr/rec.onnx",
            ):
                p = models / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"x")

            ok, missing = runtime.check_models_complete(models, py_exe=None)
            self.assertTrue(ok)
            self.assertEqual(missing, [])
            resolved = runtime.find_figure_classifier_dir(models)
            self.assertIsNotNone(resolved)
            assert resolved is not None
            self.assertEqual(resolved.name, "docling-project--DocumentFigureClassifier-v2.5")

            # Add v2.0 alongside v2.5: v2.5 must still win
            v20 = models / "docling-project--DocumentFigureClassifier-v2.0" / "model.safetensors"
            v20.parent.mkdir(parents=True, exist_ok=True)
            v20.write_bytes(b"x")
            resolved_both = runtime.find_figure_classifier_dir(models)
            assert resolved_both is not None
            self.assertEqual(resolved_both.name, "docling-project--DocumentFigureClassifier-v2.5")
            self.assertIn(
                "docling-project--DocumentFigureClassifier-v2.5",
                runtime.resolve_required_model_subdirs(models),
            )


if __name__ == "__main__":
    unittest.main()
