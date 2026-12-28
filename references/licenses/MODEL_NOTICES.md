# Offline ML Model License Notices

## License Boundary

The `reapmd` project files are licensed under the **PolyForm Noncommercial License 1.0.0** (`https://polyformproject.org/licenses/noncommercial/1.0.0`).

That license applies **only** to `reapmd` code and documentation. The cached machine-learning model weights bundled in or downloaded into the offline models directory are **NOT** licensed under PolyForm Noncommercial License 1.0.0. Each model remains governed solely by its upstream permissive license listed below.

Full verbatim texts for `Apache-2.0.txt` and `CDLA-Permissive-2.0.txt` are included alongside this file.

## Model Inventory

| Model Directory | Upstream Repository / Source | Copyright / Author | License |
| :--- | :--- | :--- | :--- |
| `docling-project--docling-layout-heron` | `https://huggingface.co/docling-project/docling-layout-heron` (RTDetrV2) | IBM Corp. / Docling Project | Apache-2.0 |
| `docling-project--docling-models` | `https://huggingface.co/docling-project/docling-models` (TableFormer) | IBM Corp. / Docling Project | CDLA-Permissive-2.0 |
| `docling-project--CodeFormulaV2` | `https://huggingface.co/docling-project/CodeFormulaV2` (Idefics3 / SmolDocling family) | IBM Corp. / Docling Project | CDLA-Permissive-2.0 |
| `docling-project--DocumentFigureClassifier-v2.5` (or `v2.0`) | `https://huggingface.co/docling-project/DocumentFigureClassifier-v2.5` / `DocumentFigureClassifier-v2.0` (base: `google/efficientnet-b0`) | IBM Corp. / Docling Project (base: Google) | MIT (`v2.5`) / Apache-2.0 (`v2.0` & base) |
| `RapidOcr` | `https://modelscope.cn/models/RapidAI/RapidOCR` / PaddleOCR (`PP-OCRv4`, `PP-OCRv6`, `ch_ppocr_mobile_v2.0_cls`) | PaddlePaddle Authors / RapidAI | Apache-2.0 |

## Apache-2.0 §4(b) Conversion Notice (RapidOCR / PaddleOCR Weights)

Per Apache-2.0 Section 4(b) and the upstream `rapidocr` `MODEL_LICENSES.md` (included verbatim as `RAPIDOCR_MODEL_LICENSES.md`), the RapidOCR ONNX and PyTorch model files are format-converted derivatives of upstream PaddleOCR checkpoints (Apache-2.0) prepared by the RapidAI project for offline ONNX Runtime and PyTorch inference. `RAPIDOCR_MODEL_LICENSES.md` Section 6 lists SHA-256 hashes for the 3 default ONNX artifacts (`PP-OCRv6_det_small.onnx`, `PP-OCRv6_rec_small.onnx`, and `ch_ppocr_mobile_v2.0_cls_mobile.onnx`), while local `RapidOcr/` caches created by `docling` may also contain PyTorch `.pth` conversions, legacy `PP-OCRv4` `.onnx`/`.pth` conversions, and dictionary files (`ppocrv6_dict.txt`, `ppocr_keys_v1.txt`). All are format-converted derivatives of official PaddleOCR models under Apache-2.0 (copyright Baidu / PaddlePaddle Authors, converted by RapidAI) and are subject to the same Apache-2.0 Section 4(b) modification notice. Users redistributing these weights must retain `Apache-2.0.txt`, this notice, and `RAPIDOCR_MODEL_LICENSES.md`.

## Excluded Non-Free Third-Party Assets

Third-party visualization fonts such as `RapidOcr/fonts/FZYTK.TTF` (`FZYaoTi`, Copyright Founder Corporation) are **explicitly excluded** from RapidOCR's Apache-2.0 license grant and are **never required** by `reapmd` at runtime. `reapmd setup` (`src/reapmd/setup_env.py`) strips and excludes `RapidOcr/fonts/` and all `*.ttf`, `*.ttc`, and `*.otf` files under `RapidOcr/` during prefetch, import, and export. `reapmd setup --export-models` exports strictly the 5 required model directories listed in the Model Inventory plus `models/LICENSES/`, excluding any unrelated models cached in the local directory.
