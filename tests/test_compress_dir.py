import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import compress_dir


class CompressDirTests(unittest.TestCase):
    def test_get_aligned_length_rounds_up(self):
        self.assertEqual(compress_dir.get_aligned_length(5, 4), 8)
        self.assertEqual(compress_dir.get_aligned_length(8, 4), 8)
        self.assertEqual(compress_dir.get_aligned_length(3, 1), 3)

    def test_compress_files_zero_pads_each_output(self):
        with tempfile.TemporaryDirectory() as indir, tempfile.TemporaryDirectory() as outdir:
            files = ["0000.bin", "0001.bin"]
            payloads = [b"ABCDEFG", b"XYZ"]

            with mock.patch.object(compress_dir.rz, "compress_file", side_effect=payloads):
                offsets = compress_dir.compress_files(files, indir, outdir, 0, 4, 9)

            self.assertEqual(offsets, [0, 8, 12])
            self.assertEqual((Path(outdir) / "0000.bin.gz").read_bytes(), b"ABCDEFG\x00")
            self.assertEqual((Path(outdir) / "0001.bin.gz").read_bytes(), b"XYZ\x00")

    def test_compress_files_raises_clear_error_when_gzip_fails(self):
        with tempfile.TemporaryDirectory() as indir, tempfile.TemporaryDirectory() as outdir:
            with mock.patch.object(compress_dir.rz, "compress_file", return_value=None):
                with self.assertRaisesRegex(RuntimeError, "0000.bin"):
                    compress_dir.compress_files(["0000.bin"], indir, outdir, 0, 2, 9)

    def test_main_writes_xored_offsets_table(self):
        with tempfile.TemporaryDirectory() as indir, tempfile.TemporaryDirectory() as outdir:
            for filename in ["0001.bin", "0000.bin"]:
                (Path(indir) / filename).write_bytes(b"placeholder")

            offsets_path = Path(outdir) / "offsets.bin"
            with offsets_path.open("wb") as offsets_file:
                with mock.patch.object(
                    compress_dir.rz,
                    "compress_file",
                    side_effect=[b"AAA", b"BB"],
                ):
                    compress_dir.main(indir, outdir, offsets_file, 5, 0x1234, 1, 9, 0)

            self.assertEqual(
                offsets_path.read_bytes(),
                struct.pack(">IIIII", 0x1234, 20, 23, 25, 0),
            )


if __name__ == "__main__":
    unittest.main()
