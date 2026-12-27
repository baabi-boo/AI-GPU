# SPDX-License-Identifier: Apache-2.0
"""Independent signed row-major GEMM and cold pair fixtures."""

from dataclasses import dataclass
import hashlib
from random import Random
import struct


def need(condition, detail):
    if not condition:
        raise AssertionError(detail)


def sha(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Case:
    name: str
    m: int
    k: int
    n: int
    a: bytes
    b: bytes
    seed: int | None = None
    encoding: str = "stored"

    def __post_init__(self):
        need(len(self.a) == self.m*self.k and len(self.b) == self.k*self.n, f"invalid input for {self.name}")

    @property
    def dims(self):
        return self.m, self.k, self.n

    def options(self):
        seed = ["--seed", str(self.seed)] if self.seed is not None else []
        return ["--m", str(self.m), "--k", str(self.k), "--n", str(self.n), *seed]

    def positions(self):
        return [(r, c, p) for r in range(0, self.m, 4)
                for c in range(0, self.n, 4) for p in range(0, self.k, 16)]

    def exact(self):
        left = tuple(struct.iter_unpack(f"{self.k}b", self.a))
        right = tuple(struct.iter_unpack(f"{self.n}b", self.b))
        result = [[0]*self.n for _ in left]
        for t, values in enumerate(right):
            for i, row in enumerate(left):
                multiplier = row[t]
                for j, value in enumerate(values):
                    result[i][j] += multiplier * value
        return b"".join(x.to_bytes(4, "little", signed=True) for row in result for x in row)


def check_packed(case, origin, image):
    """Read each row back as eight signed bytes and compare to the original full matrices."""
    words = list(struct.iter_unpack("8b", image))
    need(len(words) == 16, f"{case.name}: incomplete TMEM image")
    vectors = [lo + hi for lo, hi in zip(words[:8], words[8:], strict=True)]
    if origin is None:
        need(all(x == 0 for vector in vectors for x in vector), "dummy not completely zero")
    else:
        r, c, p = origin
        for index, vector in enumerate(vectors):
            if index < 4:
                row = r + index
                expected = case.a[row*case.k:(row+1)*case.k][p:p+16]
            else:
                col = c + index - 4
                expected = case.b[col::case.n][p:p+16] if col < case.n else b""
            want = struct.unpack("16b", expected.ljust(16, b"\0"))
            need(vector == want, f"{case.name}/{origin}: vector {index} {vector} != {want}")
    return tuple(sum(x*y for x, y in zip(a, b, strict=True)) for a in vectors[:4] for b in vectors[4:])


def seeded(name, m, k, n, seed, encoding="stored"):
    rng = Random(seed)
    stream = bytes(rng.randrange(-128, 128) % 256 for _ in range((m+n)*k))
    return Case(name, m, k, n, stream[:m*k], stream[m*k:], seed, encoding)


ANCHORS = {
    "columns": "ab52d5310fb9c8247e2533dc1e03dc77f2ac05a576c8355507b5688da3ffa971",
    "depth": "2eac225feb82a99973018581b4391e28dfced7e56fb8ac5b49fe46b1b0c641e3",
    "tails": "46f1e491255eb50b85e97bdac40cb2604684a8c4742909e16e208b027d14698f",
}


def smoke():
    yield seeded("columns", 4, 16, 8, 246)
    yield seeded("depth", 8, 32, 8, 246)
    yield seeded("tails", 7, 19, 5, 246)
    yield seeded("odd", 9, 16, 4, 0x5B02)
    yield Case("single", 1, 1, 1, b"\x80", b"\x7f")
    yield Case("fixed-repeat", 4, 32, 8, b"\x80"*128, b"\x80"*256, encoding="fixed")


def directed():
    yield Case("zeros", 3, 9, 7, bytes(27), bytes(63))
    yield Case("ones", 9, 16, 4, b"\x01"*144, b"\x01"*64)
    yield Case("minimum", 4, 16, 8, b"\x80"*64, b"\x80"*128)
    yield Case("maximum", 4, 16, 8, b"\x7f"*64, b"\x7f"*128)
    yield Case("mixed", 4, 16, 8, b"\x7f"*64, b"\x80"*128)
    yield Case("alternating-units", 8, 24, 4, b"\xff\x01"*96, b"\x01\xff"*48)
    yield Case("segment-cancel", 4, 16, 8, (b"\x7f"*8 + b"\x81"*8)*4, b"\x7f"*128)
    yield Case("depth-cancel", 4, 32, 4, b"\x80"*128, b"\x7f"*64 + b"\x81"*64)
    yield Case("basis", 16, 16, 4, bytes(int(i == j) for i in range(16) for j in range(16)),
               bytes((137 + 31*i + 7*j) % 256 for i in range(16) for j in range(4)))
    yield Case("asymmetric", 5, 17, 7, bytes((27*i+11) % 256 for i in range(85)),
               bytes((91*i+57) % 256 for i in range(119)))
    for k in (16, 33):
        yield Case(f"lane-{k-1}", 3, k, 5, (bytes(k-1) + b"\x80")*3,
                   bytes((k-1)*5) + bytes((10, 37, 128, 254, 63)))


def random_cases(count):
    rng = Random(0xD5A1)
    for i in range(count):
        yield seeded(f"random-{i:03d}", rng.randint(1, 17), rng.randint(1, 80), rng.randint(1, 13),
                     rng.getrandbits(32))


def compare_dense(case, actual):
    expected = case.exact()
    need(len(actual) == len(expected), f"{case.name}: incorrect dense byte count {len(actual)}")
    for i in range(0, len(actual), 4):
        if actual[i:i+4] != expected[i:i+4]:
            r, c = divmod(i//4, case.n)
            raise AssertionError(f"{case.name} seed={case.seed} [{r},{c}] depth=[0,{case.k}) "
                                 f"want={int.from_bytes(expected[i:i+4], 'little', signed=True)} "
                                 f"got={int.from_bytes(actual[i:i+4], 'little', signed=True)}")
    if case.name in ANCHORS:
        need(sha(actual) == ANCHORS[case.name], f"{case.name}: audit digest changed")
