# SPDX-License-Identifier: Apache-2.0
"""Compare the native host packer against the Python file protocol without a device."""

from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "sw" / "tools" / "dxa_int8_gemm"))

from dxa_gemm.reference import generate, check_dense, check_tile
from dxa_gemm.tiles import Shape, TILE_VALUES, Reduction, pack, gzip_member
from dxa_gemm.wire import FIRST, SECOND, HEADER, RECORD, decode_frame


def dot(image):
    signed = memoryview(image).cast("b")
    values = []
    for row in range(4):
        for col in range(4):
            values.append(sum(
                signed[segment + 8 * row + lane] * signed[segment + 32 + 8 * col + lane]
                for lane in range(8) for segment in (0, 64)
            ))
    return values


def generate_capture(directory, shape):
    a, b = generate(shape, 274)
    (directory / "A.i8").write_bytes(a)
    (directory / "B.i8").write_bytes(b)
    reduction = Reduction(shape)
    tiles = iter(shape.plan())
    for index in range(1, shape.pairs + 1):
        folder = directory / f"pair-{index:04d}"
        folder.mkdir()
        frame = bytearray(HEADER.pack(b"DXARSLT1", 1, 2, 92))
        for name, identity in (("first.gz", FIRST), ("second.gz", SECOND)):
            tile = next(tiles)
            image = pack(shape, a, b, tile)
            (folder / name).write_bytes(gzip_member(image, "stored"))
            cells = dot(image)
            check_tile(shape, a, b, tile, cells)
            reduction.add(tile, cells)
            frame.extend(RECORD.pack(
                identity.slot, identity.desc, identity.install, identity.write, identity.read,
                identity.close, 0, identity.epoch, identity.prepare, identity.destination, 64, 0,
            ))
            frame.extend(TILE_VALUES.pack(*cells))
        decode_frame(frame)
        (folder / "stdout.bin").write_bytes(frame)
    c = reduction.finish()
    check_dense(shape, a, b, c)
    (directory / "C.i32le").write_bytes(c)


def main():
    executable = Path("test_cold_capture").resolve(strict=True)
    for shape in (Shape(1, 1, 1), Shape(7, 19, 5), Shape(9, 41, 12), Shape(4, 1041, 4)):
        with TemporaryDirectory(dir=".") as temp:
            root = Path(temp)
            generate_capture(root, shape)
            command = [str(executable), str(shape.m), str(shape.k), str(shape.n),
                       "A.i8", "B.i8", "C.i32le", "."]
            subprocess.run(command, cwd=root, check=True)
            injected = root / "pair-0001" / "stdout.bin"
            payload = bytearray(injected.read_bytes())
            payload[136:140] = struct.pack("<I", 0x7fffffff)
            injected.write_bytes(payload)
            result = subprocess.run(command, cwd=root, capture_output=True)
            if result.returncode != 1 or b"reduction.receive" not in result.stderr:
                raise RuntimeError("host capture checker failed to reject a changed second result")


if __name__ == "__main__":
    main()
