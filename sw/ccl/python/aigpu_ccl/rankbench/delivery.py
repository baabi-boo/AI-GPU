# SPDX-License-Identifier: Apache-2.0
"""Select and record local owner artifacts before executing a scored phase."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
import hashlib
import os
from pathlib import Path

from .. import owner, retrieval
from .._util import choice, integer
from ..launcher import Worker
from ..owner import _native
from .continuity import digest


@dataclass(frozen=True, slots=True)
class Installation:
    """Portable observations of the selected user-space DSO and optional kernel.

    These file digests diagnose differing deployments on a trusted
    machine. There is no authentication or isolation of native code.
    """

    backend: str
    abi: int
    library_bytes: int
    library_sha256: str
    image_bytes: int
    image_sha256: str | None

    def __post_init__(self):
        choice(self.backend, ("host", "simx"), "backend")
        integer(self.abi, "owner ABI", _native.VERSION, _native.VERSION)
        integer(self.library_bytes, "owner library size", (1 << 63) - 1, 1)
        digest(self.library_sha256)
        integer(self.image_bytes, "kernel size", (1 << 63) - 1)
        if self.backend == "simx":
            if not self.image_bytes:
                raise ValueError("empty SimX owner kernel")
            digest(self.image_sha256)
        elif self.image_bytes or self.image_sha256 is not None:
            raise ValueError("unexpected kernel for a host owner")


def _absolute(name):
    value = os.environ.get(name)
    if not value or not Path(value).is_absolute():
        raise ValueError(f"set {name} to an absolute path for private owner workers")
    return _native.image(value)


def _signature(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        while chunk := stream.read(1 << 20):
            value.update(chunk)
    return size, value.hexdigest()


@dataclass(frozen=True, slots=True)
class _Files:
    library: Path
    image: Path | None
    observation: Installation

    @classmethod
    def read(cls, backend):
        if backend == "host":
            library = _absolute("AIGPU_OWNER_LIBRARY")
            image = None
            capability = _native.HOST
        else:
            if os.environ.get("VORTEX_DRIVER") != "simx":
                raise ValueError("SimX scoring requires VORTEX_DRIVER=simx")
            library = _absolute("AIGPU_OWNER_SIMX")
            image = _absolute("AIGPU_OWNER_IMAGE")
            capability = _native.SIMX
        api = _native.library(library)
        if not api.Backends() & capability:
            raise ValueError(f"owner library does not provide backend {backend}")
        kernel = _signature(image) if image else (0, None)
        identity = Installation(backend, api.Version(), *_signature(library), *kernel)
        return cls(library, image, identity)

    def open(self, policy):
        if self.image is None:
            return owner.Engine.host(self.library, limits=policy.limits)
        return owner.Engine.simx(self.library, self.image, limits=policy.limits,
                                 block_threads=policy.block_threads)


def preflight(study):
    """Inspect available APIs and files. Only a worker can open the actual simulator."""
    observed = {}
    for phase in study.phases:
        policy = phase.scoring
        if policy is not None and policy.backend not in observed:
            _absolute("AIGPU_CCL_LIBRARY")
            _absolute("AIGPU_DRM_LIB")
            observed[policy.backend] = _Files.read(policy.backend).observation
    return observed


def workers(directory, ticket, size):
    command = "aigpu_ccl.rankbench.member"
    if ticket.installation is None:
        return (Worker.module(command, (directory,)),) * size
    # Native simulator libraries can emit per-process files. Never
    # let two workers write the same default stats path.
    result = []
    for rank in range(size):
        scratch = directory / f"cwd-{rank}"
        scratch.mkdir(mode=0o700)
        result.append(Worker.module(command, (directory,), directory=scratch))
    return tuple(result)


@contextmanager
def resources(study, ticket):
    """Borrow one engine for the group, validating the parent's artifact observations."""
    policy = study.phases[ticket.ordinal].scoring
    if policy is None:
        if ticket.installation is not None:
            raise ValueError("unexpected owner installation")
        yield study.resources
        return
    files = _Files.read(policy.backend)
    if files.observation != ticket.installation:
        raise ValueError("owner deployment changed before startup")
    with files.open(policy) as engine:
        scorer = retrieval.Scorer(engine, fit=policy.fit, verify=policy.verify)
        yield replace(study.resources, scorer=scorer)
