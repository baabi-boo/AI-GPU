# SPDX-License-Identifier: Apache-2.0
"""B2 software board, stream replay, queue packets and checkpoint archives.

Create a Runtime with the absolute path to a configured libaigpu_drm.so.
Each owned reference supports a context manager and explicit close(). A
retained reference can be closed independently. No device nodes are used.
"""

from ._base import DriverError, Progress, Status
from .cache import Before, Cache, Demand, Fault, History, Page, Service, Survey, Trim, Victim
from .config import (
    Access, Action, Advice, Domain, FaultPolicy, ImageLimits, Location, PAGE_BYTES, PUBLIC,
    Pressure, Priority, Quota, Reclaim, Resources, Retention, Slice, SliceState, Storage, Window, WorkingSet,
)
from .device import Board, Event, Events, File, Inventory, Lease, Reservation, Runtime, SliceInfo
from .health import Ecc, ErrorKind, Health, Limits, Observation, Quarantine, Reason, Sample, Sensors, Unit
from .host import (
    Bridge, Buffer, Command, Completion, Context, Executable, ExecutionError, Graph, Node, Plan,
    Readback, Run, Stream, StreamEvent, Ticket,
)
from .images import Binding, Delta, Image, ImageObject, ImagePage, ImageView, Journal, Log, Record, Restored, Revision
from .program import (
    BatchReport, Batches, Budget, Compare, Instruction, Move, Operation, PacketLimits, Program, Report, Scope,
)
from .region import Region, View

__all__ = [
    "Ecc", "ErrorKind", "Health", "Limits", "Observation", "Quarantine", "Reason", "Sample", "Sensors", "Unit",
    "Access", "Action", "Advice", "BatchReport", "Batches", "Before", "Binding", "Board", "Bridge",
    "Budget", "Buffer", "Cache", "Command", "Compare", "Completion", "Context", "Delta", "Demand",
    "Domain", "DriverError", "Event", "Events", "Executable", "ExecutionError", "Fault", "FaultPolicy",
    "File", "Graph", "History", "Image", "ImageLimits", "ImageObject", "ImagePage", "ImageView",
    "Instruction", "Inventory", "Journal", "Lease", "Location", "Log", "Move", "Node", "Operation",
    "PAGE_BYTES", "PUBLIC", "PacketLimits", "Page", "Plan", "Pressure", "Priority", "Program",
    "Progress", "Quota", "Readback", "Reclaim", "Record", "Region", "Report", "Reservation", "Resources",
    "Restored", "Retention", "Revision", "Run", "Runtime", "Scope", "Service", "Slice", "SliceInfo",
    "SliceState", "Status", "Storage", "Stream", "StreamEvent", "Survey", "Ticket", "Trim", "Victim",
    "View", "Window", "WorkingSet",
]
