# Required Notice: Copyright 2027 Viktar Hryhoryeu
"""Unit tests for setup_env Tar Slip hardening and prefetch_models safety."""

from __future__ import annotations

import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SRC_DIR = Path(__file__).resolve().parent.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from reapmd import setup_env


def _build_tar(path: Path, entries: list[tuple[tarfile.TarInfo, bytes | None]]) -> Path:
    with tarfile.open(path, "w:gz") as tf:
        for info, payload in entries:
            if payload is None:
                tf.addfile(info)
            else:
                info.size = len(payload)
                tf.addfile(info, io.BytesIO(payload))
    return path


class TestImportModelsArchive(unittest.TestCase):
    def _assert_rejected(self, info: tarfile.TarInfo, payload: bytes | None = b"evil") -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "bad.tar.gz"
            target_dir = root / "dest" / "models"
            _build_tar(archive, [(info, payload if info.isfile() else None)])
            with self.assertRaises(ValueError):
                setup_env.import_models_archive(archive, target_dir)

    def test_rejects_parent_traversal(self) -> None:
        info = tarfile.TarInfo(name="models/../../escape.txt")
        self._assert_rejected(info)

    def test_rejects_absolute_posix_path(self) -> None:
        info = tarfile.TarInfo(name="/etc/passwd")
        self._assert_rejected(info)

    def test_rejects_unc_posix_path(self) -> None:
        info = tarfile.TarInfo(name="//server/share/file.bin")
        self._assert_rejected(info)

    def test_rejects_windows_drive_path(self) -> None:
        info = tarfile.TarInfo(name="C:/Windows/System32/evil.dll")
        self._assert_rejected(info)

    def test_rejects_windows_drive_relative_path(self) -> None:
        info = tarfile.TarInfo(name="D:evil.bin")
        self._assert_rejected(info)

    def test_rejects_windows_backslash_traversal(self) -> None:
        info = tarfile.TarInfo(name=r"models\..\..\evil.bin")
        self._assert_rejected(info)

    def test_rejects_windows_unc_backslash_path(self) -> None:
        info = tarfile.TarInfo(name=r"\\server\share\evil.bin")
        self._assert_rejected(info)

    def test_rejects_null_byte_path(self) -> None:
        # Tar headers are NUL-terminated on write, so test the member validator directly.
        info = tarfile.TarInfo(name="models/ok\x00evil.bin")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                setup_env._validate_archive_member(info, Path(tmp).resolve())

    def test_rejects_dot_root_entry(self) -> None:
        info = tarfile.TarInfo(name=".")
        info.type = tarfile.DIRTYPE
        self._assert_rejected(info, payload=None)

    def test_rejects_symlink(self) -> None:
        info = tarfile.TarInfo(name="models/link")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        self._assert_rejected(info, payload=None)

    def test_rejects_hardlink(self) -> None:
        info = tarfile.TarInfo(name="models/hardlink")
        info.type = tarfile.LNKTYPE
        info.linkname = "models/other"
        self._assert_rejected(info, payload=None)

    def test_rejects_fifo(self) -> None:
        info = tarfile.TarInfo(name="models/pipe")
        info.type = tarfile.FIFOTYPE
        self._assert_rejected(info, payload=None)

    def test_rejects_char_device(self) -> None:
        info = tarfile.TarInfo(name="models/dev")
        info.type = tarfile.CHRTYPE
        info.devmajor = 1
        info.devminor = 3
        self._assert_rejected(info, payload=None)

    def test_rejects_block_device(self) -> None:
        info = tarfile.TarInfo(name="models/blk")
        info.type = tarfile.BLKTYPE
        info.devmajor = 1
        info.devminor = 0
        self._assert_rejected(info, payload=None)

    def test_valid_archive_imports_and_purges_nonfree_fonts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "valid.tar.gz"
            target_dir = root / "cache" / "custom_models"

            f1 = tarfile.TarInfo(name="models/docling-project--docling-layout-heron/model.safetensors")
            f2 = tarfile.TarInfo(name="models/LICENSES/Apache-2.0.txt")
            bad_font = tarfile.TarInfo(name="models/RapidOcr/fonts/FZYTK.TTF")
            _build_tar(
                archive,
                [
                    (f1, b"weights"),
                    (f2, b"Apache License"),
                    (bad_font, b"font-bytes"),
                ],
            )
            setup_env.import_models_archive(archive, target_dir)

            self.assertTrue((target_dir / "docling-project--docling-layout-heron" / "model.safetensors").is_file())
            self.assertEqual((target_dir / "LICENSES" / "Apache-2.0.txt").read_bytes(), b"Apache License")
            self.assertFalse((target_dir / "RapidOcr" / "fonts").exists())

    def test_fallback_safe_extract_without_data_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "valid_fallback.tar.gz"
            target_dir = root / "cache" / "models"
            d1 = tarfile.TarInfo(name="models/RapidOcr")
            d1.type = tarfile.DIRTYPE
            f1 = tarfile.TarInfo(name="models/RapidOcr/det.onnx")
            _build_tar(archive, [(d1, None), (f1, b"onnx-data")])

            real_hasattr = hasattr

            def fake_hasattr(obj: object, name: str) -> bool:
                if obj is tarfile and name == "data_filter":
                    return False
                return real_hasattr(obj, name)

            with mock.patch("builtins.hasattr", side_effect=fake_hasattr):
                setup_env.import_models_archive(archive, target_dir)

            self.assertEqual((target_dir / "RapidOcr" / "det.onnx").read_bytes(), b"onnx-data")


class TestPrefetchModels(unittest.TestCase):
    def test_passes_target_dir_via_sys_argv_not_interpolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tricky_dir = Path(tmp) / "models') + __import__('os').system('echo pwn"
            fake_py = Path(tmp) / "python3"
            with mock.patch.object(setup_env, "_run") as mock_run:
                setup_env.prefetch_models(fake_py, tricky_dir)
                mock_run.assert_called_once()
                cmd = mock_run.call_args[0][0]
                self.assertEqual(cmd[0], str(fake_py))
                self.assertEqual(cmd[1], "-c")
                self.assertIn("sys.argv[1]", cmd[2])
                self.assertNotIn(str(tricky_dir), cmd[2])
                self.assertEqual(cmd[3], str(tricky_dir))


if __name__ == "__main__":
    unittest.main()
