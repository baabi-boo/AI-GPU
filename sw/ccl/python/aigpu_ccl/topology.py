# SPDX-License-Identifier: Apache-2.0
"""Directed rank groups used by the collective planner."""

from __future__ import annotations

import ctypes as ct
from dataclasses import dataclass

from . import _abi
from ._util import FABRICS, choice, instance, integer, sequence


def _field(value, name):
    return integer(value, name, _abi.EVERY_RANK)


@dataclass(frozen=True, slots=True)
class Endpoint:
    host: int
    device: int
    die: int = 0
    partition: int = 0

    def _native(self):
        return _abi.Endpoint(_field(self.host, "host"), _field(self.device, "device"),
                             _field(self.die, "die"), _field(self.partition, "partition"))


@dataclass(frozen=True, slots=True)
class Profile:
    """The default models unit cost per byte with no launch latency."""
    fabric: str = "local"
    latency_ns: int = 0
    bytes_per_us: int = 1000

    def _native(self):
        return _abi.Profile(choice(self.fabric, FABRICS, "fabric"),
                            _field(self.latency_ns, "latency"),
                            integer(self.bytes_per_us, "bandwidth", _abi.EVERY_RANK, 1))

    @classmethod
    def _from(cls, record):
        return cls(FABRICS[record.fabric], record.latency_ns, record.bytes_per_us)


@dataclass(frozen=True, slots=True)
class Link:
    source: int
    destination: int
    profile: Profile = Profile()
    port: int = 0
    contention: int = 0

    def _native(self):
        return _abi.Link(_field(self.source, "source"), _field(self.destination, "destination"),
                         instance(self.profile, Profile, "link profile")._native(),
                         _field(self.port, "port"), _field(self.contention, "contention"))


@dataclass(frozen=True, slots=True)
class TopologyInfo:
    ranks: int
    links: int
    groups: int


class Topology(_abi.Owned):
    """A strongly connected graph. Close it when done compiling plans."""

    __slots__ = ()

    @classmethod
    def uniform(cls, ranks, profile=Profile(), *, library=None):
        count = integer(ranks, "ranks", _abi.MAX_RANKS, 1)
        connection = instance(profile, Profile, "profile")._native()
        api = _abi.library(library)
        return cls._create(api, api.CreateUniform, count, ct.byref(connection))

    @classmethod
    def grouped(cls, dies_per_device, intra, inter, *, library=None):
        values = sequence(dies_per_device, "dies per device", minimum=1)
        sizes = [integer(n, "dies", _abi.MAX_RANKS, 1) for n in values]
        counts = (_abi.U32 * len(sizes))(*sizes)
        local = instance(intra, Profile, "intra-device profile")._native()
        remote = instance(inter, Profile, "inter-device profile")._native()
        api = _abi.library(library)
        return cls._create(api, api.CreateGrouped, counts, len(counts), ct.byref(local),
                           ct.byref(remote))

    @classmethod
    def directed(cls, endpoints, links, *, library=None):
        nodes = sequence(endpoints, "endpoints", minimum=1)
        paths = sequence(links, "links", maximum=65536)
        ranks = (_abi.Endpoint * len(nodes))()
        connections = (_abi.Link * len(paths))()
        for index, endpoint in enumerate(nodes):
            ranks[index] = instance(endpoint, Endpoint, "endpoint")._native()
        for index, link in enumerate(paths):
            connections[index] = instance(link, Link, "link")._native()
        api = _abi.library(library)
        return cls._create(api, api.CreateTopology, ranks, len(ranks), connections, len(connections))

    @property
    def info(self):
        item = self._get(_abi.TopologyInfo, self._api.GetTopology)
        return TopologyInfo(item.ranks, item.links, item.groups)

    def subset(self, ranks):
        """Induced subgraph in the new rank order, with no path through omitted ranks."""
        values = sequence(ranks, "subgroup ranks", minimum=1)
        members = (_abi.U32 * len(values))(*(_field(x, "rank") for x in values))
        with self._lease() as handle:
            return Topology._create(self._api, self._api.Subset, handle, members, len(values))

    def endpoint(self, rank):
        item = self._get(_abi.Endpoint, self._api.GetEndpoint, _field(rank, "rank"))
        return Endpoint(item.host, item.device, item.die, item.partition)

    def rank(self, endpoint):
        node = instance(endpoint, Endpoint, "endpoint")._native()
        return self._get(_abi.U32, self._api.GetRank, ct.byref(node)).value

    def link(self, index):
        item = self._get(_abi.Link, self._api.GetLink, integer(index, "link index"))
        return Link(item.source, item.destination, Profile._from(item.profile),
                    item.port, item.contention)
