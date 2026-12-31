# SPDX-License-Identifier: Apache-2.0
"""Address ownership, bounds and byte-level initialization tracking."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass

from .binary import require
from .intervals import Ranges

ADDRESS_LIMIT = 1 << 64
MAX_TRANSFER = 1 << 30
MAX_CHUNKS = 1 << 20
MAX_REGIONS = 1 << 18
SPACES = frozenset(("global", "local", "constant", "private", "tmem", "host"))


def unsigned(value, name, *, maximum=ADDRESS_LIMIT - 1):
    if isinstance(value, str) and len(value) <= 18 and value.startswith("0x"):
        try:
            value = int(value, 16)
        except ValueError:
            pass
    require(type(value) is int and 0 <= value <= maximum, f"invalid {name}")
    return value


def span(start, size, *, limit=ADDRESS_LIMIT):
    require(type(start) is int and type(size) is int and 0 <= start < start + size <= limit,
            "empty or wrapping address range")
    return start, start + size


def label(value, name):
    require(isinstance(value, str) and 1 <= len(value) <= 512 and
            all(ch.isprintable() for ch in value), f"invalid {name}")
    return value


@dataclass(frozen=True, slots=True)
class Allocation:
    name: str
    base: int
    size: int
    permissions: str = "rw"
    space: str = "global"
    owner: str = ""
    initialized: bool = False

    def __post_init__(self):
        label(self.name, "allocation name")
        span(self.base, self.size)
        require(isinstance(self.space, str) and self.space in SPACES, "unknown address space")
        require(self.permissions in ("r", "w", "rw", "rx", "rwx"), "invalid permissions")
        require(type(self.initialized) is bool, "invalid initialization flag")
        if self.owner != "":
            label(self.owner, "owner")
        if self.space in ("local", "private", "tmem"):
            require(self.owner, f"{self.space} requires an owner")

    @property
    def end(self):
        return self.base + self.size

    @property
    def domain(self):
        return self.space, self.owner

    @classmethod
    def from_record(cls, obj):
        require(isinstance(obj, dict), "expected allocation object")
        require(set(obj) <= {"name", "base", "size", "space", "owner", "permissions", "initialized"},
                "unknown allocation fields")
        return cls(obj.get("name"), unsigned(obj.get("base"), "base"),
                   unsigned(obj.get("size"), "size"), obj.get("permissions", "rw"),
                   obj.get("space", "global"), obj.get("owner", ""), obj.get("initialized", False))


@dataclass(frozen=True, slots=True)
class Fault:
    reason: str
    address: int
    size: int
    allocation: str | None
    offset: int | None = None

    def __str__(self):
        what = f"0x{self.address:x}+{self.size}"
        if self.allocation is not None:
            what += f" ({self.allocation}{self.offset:+})"
        return f"{self.reason} at {what}"


class Domain:
    def __init__(self):
        self.bases = []
        self.areas = {}
        self.retired = {}
        self.dead = []

    def insert(self, area):
        pos = bisect_left(self.bases, area.base)
        if pos > 0:
            require(self.areas[self.bases[pos - 1]].end <= area.base, "overlapping allocations")
        if pos < len(self.bases):
            require(area.end <= self.bases[pos], "overlapping allocations")
        self.bases.insert(pos, area.base)
        self.areas[area.base] = area

    def remove(self, area):
        require(self.areas.get(area.base) == area, "allocation no longer live")
        del self.areas[area.base]
        self.bases.pop(bisect_left(self.bases, area.base))
        # Keep the newest retired allocation covering each byte. A smaller
        # reuse can leave fragments on both sides of the new interval.
        lo = bisect_left(self.dead, area.base)
        hi = bisect_left(self.dead, area.end)
        if lo and self.retired[self.dead[lo - 1]][0] > area.base:
            lo -= 1
        fragments = {area.base: (area.end, area)}
        for base in self.dead[lo:hi]:
            end, previous = self.retired.pop(base)
            if base < area.base:
                fragments[base] = (area.base, previous)
            if end > area.end:
                fragments[area.end] = (end, previous)
        self.dead[lo:hi] = sorted(fragments)
        self.retired.update(fragments)

    def lookup(self, address, *, retired=False):
        bases = self.dead if retired else self.bases
        i = bisect_right(bases, address) - 1
        if i < 0:
            return None
        if retired:
            end, candidate = self.retired[bases[i]]
            return candidate if address < end else None
        candidate = self.areas[bases[i]]
        return candidate if address < candidate.end else None

    def nearest(self, address):
        if not self.bases:
            return None
        i = bisect_right(self.bases, address)
        if i == len(self.bases):
            return self.areas[self.bases[-1]]
        right = self.areas[self.bases[i]]
        if i == 0:
            return right
        left = self.areas[self.bases[i - 1]]
        return left if address - left.end <= right.base - address else right


class Initialized:
    """Sparse byte masks. A fully initialized allocation needs no per-page state."""

    def __init__(self):
        self.chunks = {}
        self.blocks = 0

    @staticmethod
    def masks(offset, size):
        while size:
            index, bit = divmod(offset, 512)
            count = min(size, 512 - bit)
            yield index, ((1 << count) - 1) << bit
            size -= count
            offset += count

    def write(self, area, address, size):
        if area.initialized:
            return
        require(size <= MAX_TRANSFER, "write too large for initialization tracking")
        existing = self.chunks.setdefault(area.name, {})
        for index, mask in self.masks(address - area.base, size):
            if index not in existing:
                require(self.blocks < MAX_CHUNKS, "initialization tracking budget exceeded")
                self.blocks += 1
            existing[index] = existing.get(index, 0) | mask

    def missing(self, area, address, size):
        if area.initialized:
            return None
        require(size <= MAX_TRANSFER, "read too large for initialization tracking")
        existing = self.chunks.get(area.name, {})
        for index, mask in self.masks(address - area.base, size):
            missing = mask & ~existing.get(index, 0)
            if missing:
                return area.base + 512 * index + (missing & -missing).bit_length() - 1
        return None

    def remove(self, area):
        self.blocks -= len(self.chunks.pop(area.name, {}))


class AddressSpace:
    def __init__(self, allocations=()):
        self.domains = {}
        self.live = {}
        self.generation = {}
        self.initialized = Initialized()
        self.next_id = 0
        for area in allocations:
            self.add(area)

    def add(self, allocation):
        require(allocation.name not in self.live, f"allocation {allocation.name} already exists")
        require(self.next_id < MAX_REGIONS, "allocation budget exceeded")
        domain = self.domains.setdefault(allocation.domain, Domain())
        domain.insert(allocation)
        self.live[allocation.name] = allocation
        self.next_id += 1
        self.generation[allocation.name] = self.next_id
        return self.next_id

    def release(self, name):
        label(name, "allocation name")
        require(name in self.live, f"cannot release missing allocation {name}")
        area = self.live.pop(name)
        self.domains[area.domain].remove(area)
        self.initialized.remove(area)
        del self.generation[name]
        return area

    def resolve(self, address, *, space="global", owner=""):
        domain = self.domains.get((space, owner))
        return domain.lookup(address) if domain else None

    def check(self, address, size, *, space="global", owner="", read=False, write=False,
              alignment=1, allocation=None, initialize=False, track=True):
        require(space in SPACES, "unknown memory space")
        require(read or write, "memory operation must read or write")
        require(type(address) is int and type(size) is int and size > 0, "invalid access")
        require(alignment > 0 and alignment & (alignment - 1) == 0, "invalid alignment")
        if not 0 <= address < address + size <= ADDRESS_LIMIT:
            return (Fault("address-overflow", address, size, allocation, 0),)
        domain = self.domains.get((space, owner))
        faults = []
        if allocation is not None:
            expected = self.live.get(allocation)
            if expected is None:
                return (Fault("unknown-allocation", address, size, allocation, 0),)
            if expected.domain != (space, owner):
                return (Fault("wrong-owner", address, size, allocation, address - expected.base),)
            area = expected
        else:
            area = domain.lookup(address) if domain else None
        if area is None:
            retired = domain.lookup(address, retired=True) if domain else None
            if retired:
                return (Fault("use-after-free", address, size, retired.name, address - retired.base),)
            neighbor = domain.nearest(address) if domain else None
            return (Fault("unmapped", address, size, neighbor.name if neighbor else None,
                          address - neighbor.base if neighbor else None),)
        offset = address - area.base
        if offset < 0 or address + size > area.end:
            return (Fault("out-of-bounds", address, size, area.name, offset),)
        if address % alignment:
            faults.append(Fault("misaligned", address, size, area.name, offset))
        if read and "r" not in area.permissions:
            faults.append(Fault("read-forbidden", address, size, area.name, offset))
        if write and "w" not in area.permissions:
            faults.append(Fault("write-forbidden", address, size, area.name, offset))
        if track and read and "r" in area.permissions:
            missing = self.initialized.missing(area, address, size)
            if missing is not None:
                faults.append(Fault("uninitialized", missing, 1, area.name, missing - area.base))
        if initialize and track and write and "w" in area.permissions and address % alignment == 0:
            self.initialized.write(area, address, size)
        return tuple(faults)

    def gaps(self, low, high, *, space="global", owner=""):
        domain = self.domains.get((space, owner))
        live = domain.areas.values() if domain else ()
        return Ranges((a.base, a.end) for a in live).holes(low, high)
