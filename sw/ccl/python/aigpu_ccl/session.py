# SPDX-License-Identifier: Apache-2.0
"""Private local sessions, exact manifest agreement and rank-local NumPy execution."""

from __future__ import annotations

from contextlib import contextmanager, ExitStack
import ctypes as ct
from dataclasses import dataclass
import threading

from . import _abi
from . import _transport as abi
from ._util import instance, integer, location, operand, sequence
from .plan import Plan
from .transport import Call, Counts, Limits, Metadata, Outcome, Partitions, Progress, Report


@dataclass(frozen=True, slots=True)
class Subgroup:
    child: Session | None
    members: tuple[int, ...]
    report: Report


@dataclass(frozen=True, slots=True)
class ProgramInfo:
    size: int
    agreement_bytes: int
    largest_packet: int


def _epoch(number):
    return integer(number, "epoch", abi.MAX_U64, 1)


def _buffers(size):
    return integer(size, "socket_bytes", abi.MAX_INT)


def _limits(options):
    return ct.byref(instance(options, Limits, "limits")._native())


def _call(options):
    return ct.byref(instance(options, Call, "call")._native())


class Program(_abi.Owned):
    """Immutable schedule and manifest reusable after the source plan closes."""

    __slots__ = ("_request", "_layouts", "_info", "_plan_info")

    @classmethod
    def prepare(cls, plan, *, max_bytes=None):
        api = abi.require(instance(plan, Plan, "plan")._api)
        limit = 0 if max_bytes is None else integer(max_bytes, "max_bytes", _abi.EVERY_RANK, 1)
        with plan._lease() as handle:
            obj = cls._create(api, api.Prepare, handle, limit)
        try:
            obj._request = plan.request
            obj._layouts = tuple(plan.rank_info(i) for i in range(plan.info.ranks))
            obj._plan_info = plan.info
            info = obj._get(abi.ProgramInfo, api.GetProgram)
            obj._info = ProgramInfo(info.size, info.agreement_bytes, info.largest_packet)
        except BaseException:
            obj.close()
            raise
        return obj

    @property
    def info(self):
        return self._info

    @property
    def request(self):
        return self._request

    @property
    def plan_info(self):
        return self._plan_info

    def rank_info(self, rank):
        return self._layouts[integer(rank, "rank", self.info.size - 1)]

    def _execute(self, comm, rank, source, output, call):
        layout = self.rank_info(rank)
        dtype = self.request.dtype
        with self._lease() as program:
            source = operand(source, layout.input, dtype, "rank input")
            if output is None:
                output = layout.output.allocate(dtype)
            else:
                operand(output, layout.output, dtype, "rank output", output=True)
            binding = _abi.Binding(*location(source), *location(output))
            record = self._api.query(abi.Outcome, self._api.ExecuteRank, comm, program,
                                     ct.byref(binding), _call(call))
            return Outcome._from(record, output)


class Session(_abi.Owned):
    """One rank in an ordered, blocking collective session.

    Run one independent worker per rank. The Python binding rejects
    simultaneous entry, with progress and abort permitted concurrently.
    All members must enter matching operations or arrange cancellation.
    """

    __slots__ = ("_rank", "_size", "_epoch", "_limits", "_owner")

    def _initialize(self):
        try:
            info = self._get(abi.CommInfo, self._api.GetComm)
            self._rank = info.rank
            self._size = info.size
            self._epoch = info.epoch
            self._limits = Limits._from(info.limits)
            self._owner = threading.Lock()
        except BaseException:
            self.close()
            raise
        return self

    @classmethod
    def local(cls, size, epoch, *, limits=Limits(), socket_bytes=0, library=None):
        """Create a full group for host threads. Close all returned sessions."""
        count = integer(size, "size", _abi.MAX_RANKS, 1)
        api = abi.library(library)
        with _abi.Owned._create(api, api.OpenLocal, count, _epoch(epoch), _limits(limits),
                                _buffers(socket_bytes)) as mesh:
            with mesh._lease() as world, ExitStack() as rollback:
                sessions = []
                for rank in range(count):
                    item = cls._create(api, api.LocalRank, world, rank)._initialize()
                    rollback.callback(item.close)
                    sessions.append(item)
                result = tuple(sessions)
                rollback.pop_all()
                return result

    @classmethod
    def attach(cls, rank, descriptors, epoch, *, limits=Limits(), library=None):
        """Duplicate a connected socket row. Close the originals after success."""
        entries = sequence(descriptors, "descriptors", minimum=1)
        rank = integer(rank, "rank", len(entries) - 1)
        values = [integer(fd, "descriptor", abi.MAX_INT, -1) for fd in entries]
        row = (ct.c_int * len(values))(*values)
        api = abi.library(library)
        return cls._create(api, api.Attach, rank, row, len(row), _epoch(epoch),
                           _limits(limits))._initialize()

    @classmethod
    def join(cls, startup, *, limits=Limits(), library=None):
        """Consume the trusted startup argument supplied by Job.launch once."""
        text = instance(startup, str, "startup")
        if "\0" in text:
            raise ValueError("NUL in worker startup argument")
        api = abi.library(library)
        return cls._create(api, api.Join, text.encode("ascii"), _limits(limits))._initialize()

    @property
    def rank(self):
        return self._rank

    @property
    def size(self):
        return self._size

    @property
    def epoch(self):
        return self._epoch

    @property
    def limits(self):
        return self._limits

    @property
    def progress(self):
        value = self._get(abi.Progress, self._api.GetProgress)
        return Progress(value.completed, bool(value.active), bool(value.aborted))

    def abort(self):
        """Permanently interrupt operations in this session."""
        with self._lease() as handle:
            self._api.check(self._api.Abort(handle))

    @contextmanager
    def _active(self):
        with self._lease() as handle:
            if not self._owner.acquire(blocking=False):
                raise _abi.CollectiveError(_abi.Status.INVALID_ORDER, "session already active")
            try:
                yield handle
            finally:
                self._owner.release()

    def _barrier(self, comm, call):
        report = self._api.query(abi.Report, self._api.Barrier, comm, _call(call))
        return Report._from(report)

    def barrier(self, *, call=Call()):
        with self._active() as comm:
            return self._barrier(comm, call)

    def split(self, epoch, color, key=0, *, call=Call()):
        """Participate in a split. None excludes this rank from all children."""
        with self._active() as comm:
            return self._split(comm, epoch, color, key, call)

    def _split(self, comm, epoch, color, key, call):
        membership = None
        if color is not None:
            membership = ct.byref(_abi.U32(integer(color, "color", _abi.EVERY_RANK)))
        order = integer(key, "key", _abi.EVERY_RANK)
        group = self._api.query(abi.Subgroup, self._api.Split, comm, _epoch(epoch),
                                membership, order, _call(call))
        child = None
        if group.child:
            child = Session._adopt(self._api, group.child)._initialize()
        try:
            return Subgroup(child, tuple(group.members[:group.size]), Report._from(group.report))
        except BaseException:
            if child is not None:
                child.close()
            raise

    def _gather(self, comm, record, call):
        if type(record) is not bytes:
            raise TypeError("expected a bytes record")
        api = self._api
        with _abi.Owned._create(api, api.GatherRecords, comm, record, len(record),
                                _call(call)) as data:
            with data._lease() as handle:
                directory = api.query(abi.Directory, api.GetDirectory, handle)
                records = []
                for rank in range(directory.size):
                    size = directory.lengths[rank]
                    payload = ct.create_string_buffer(size)
                    api.check(api.ReadRecord(handle, rank, payload, size))
                    records.append(payload.raw)
                return Metadata(tuple(records), Report._from(directory.report))

    def gather_records(self, record, *, call=Call()):
        """Collect arbitrary byte records in rank order."""
        with self._active() as comm:
            return self._gather(comm, record, call)

    def lengths(self, local, *, call=Call()):
        """Exchange one axis extent per member."""
        value = integer(local, "length")
        result = (_abi.Size * self.size)()
        with self._active() as comm:
            report = self._api.query(abi.Report, self._api.Lengths, comm, value, _call(call),
                                     result, self.size)
            return Partitions(tuple(result), Report._from(report))

    def counts(self, destinations, *, call=Call()):
        """Exchange one row per source to obtain an all-to-all count matrix."""
        with self._active() as comm:
            return self._counts(comm, destinations, call)

    def _counts(self, comm, destinations, call):
        count = self.size
        row = sequence(destinations, "destinations", count, count)
        entries = (_abi.Size * count)(*(integer(n, "destination length") for n in row))
        result = (_abi.Size * (count * count))()
        report = self._api.query(abi.Report, self._api.Counts, comm, entries, count,
                                 _call(call), result, len(result))
        matrix = tuple(tuple(result[i:i + count]) for i in range(0, len(result), count))
        return Counts(matrix, Report._from(report))

    def execute(self, program, source, *, output=None, call=Call()):
        """Perform one prepared operation. Inputs and output may alias.

        Program, dtype, layout and array checks precede reservation.
        On local validation failure either correct the input and enter
        the same call or abort the session to wake other workers.
        """
        instance(program, Program, "program")
        abi.compatible(self._api, program._api)
        if program.info.size != self.size:
            raise ValueError("program size differs from session size")
        with self._active() as comm:
            return program._execute(comm, self.rank, source, output, call)
