# SPDX-License-Identifier: Apache-2.0
"""Independent signed row-major GEMM and cold pair fixtures."""

from dataclasses import dataclass
import hashlib
import json
from random import Random
import struct
import zlib


def need(condition, detail):
    if not condition:
        raise AssertionError(detail)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _fixed(image, **options):
    encoder = zlib.compressobj(level=9, wbits=-15, strategy=zlib.Z_FIXED, **options)
    return encoder.compress(image) + encoder.flush()


def check_member(image, member, encoding):
    """Bind the claimed strategy to the full submitted bytes, including stored fallbacks."""
    if encoding == "tail":
        return check_tail(image, member)
    need(encoding in ("stored", "fixed") and len(image) == 128, "invalid DEFLATE mode or image")
    body = _fixed(image) if encoding == "fixed" else bytes.fromhex("0180007fff") + image
    frame = bytes.fromhex("1f8b08000000000000ff") + body + struct.pack("<II", zlib.crc32(image), 128)
    need(member == frame, f"wrong {encoding} gzip member")
    return ["fixed" if body[0] & 7 == 3 else "stored"]


def check_tail(image, member):
    """Classify a real member and check the selected block boundaries independently."""
    need(len(image) == 128 and 18 < len(member) <= 161
         and member[:10] == bytes.fromhex("1f8b08000000000000ff"), "tail member header or length")
    stream = zlib.decompressobj(31)
    need(stream.decompress(member) == image and stream.eof and not stream.unused_data,
         "tail member decoded incorrectly or has trailing bytes")
    raw = member[10:-8]
    standard = _fixed(image)
    if len(standard) + 18 <= 32:
        need(raw == standard and raw[0] & 7 == 3, "expected one compact fixed block")
        return ["fixed"]
    if image[-64:] != bytes(64):
        need(raw == bytes.fromhex("0180007fff") + image, "expected one stored block")
        return ["stored"]
    last = max(i for i, value in enumerate(image) if value)
    n = last + 2
    need(len(raw) > 5+n and raw[0] == 0 and struct.unpack_from("<HH", raw, 1) == (n, 65535-n)
         and raw[5:5+n] == image[:n] and raw[5+n] & 7 == 3, "expected stored prefix and final fixed block")
    need(raw[5+n:] == _fixed(image[n:], zdict=image[:n]), "wrong fixed zero suffix")
    return ["stored", "fixed"]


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


def check_slot(case, origin, slot, identity, image, member, payload):
    """Derive slot accounting from the actual request and paid data, including dummy and error slots."""
    rows = depth = cols = 0
    address = None
    if origin is not None:
        row, col, step = origin
        address = dict(row=row, col=col, depth=step)
        rows, depth, cols = min(4, case.m-row), min(16, case.k-step), min(4, case.n-col)
    fields = ("slot", "desc", "install", "write", "read", "close", "epoch", "prepare", "destination")
    command = dict(zip(fields, identity[:6] + identity[7:10], strict=True))
    blocks = check_member(image, member, case.encoding)
    expected = dict(identity=command, source_begin=0x25f if identity[0] == 1 else 0x240,
                    origin=address, padding=origin is None, logical=dict(m=rows, k=depth, n=cols),
                    useful_ops=2*rows*depth*cols, input_sha256=sha(image), gzip_bytes=len(member),
                    gzip_sha256=sha(member), deflate_type=int(blocks[0] == "fixed"))
    if case.encoding == "tail":
        expected["deflate_blocks"] = blocks
    if payload is not None:
        expected["payload_sha256"] = sha(payload)
    # Python's numeric equality alone would admit False as zero.
    need(json.dumps(slot, sort_keys=True) == json.dumps(expected, sort_keys=True),
         f"{case.name}: inconsistent slot metadata")


def check_request(case, argv, report, call_ns):
    expected = dict(argv=argv, encoding=case.encoding, seed=case.seed, shape=dict(m=case.m, k=case.k, n=case.n),
                    operands=dict(a_sha256=sha(case.a), b_sha256=sha(case.b), a_bytes=len(case.a), b_bytes=len(case.b)))
    actual = {key: report[key] for key in expected}
    need(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), case.name+" caller identity")
    observed = report["observed"]
    need(all(type(v) is int and v >= 0 for v in observed.values()), case.name+" counter type")
    times = [r["elapsed_ns"] for r in report["runs"]]
    host = report["elapsed_host_ns"]
    need(times and all(type(t) is int and t > 0 for t in [host, *times])
         and sum(times) == observed["elapsed_children_ns"] <= host <= call_ns, case.name+" timing")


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
