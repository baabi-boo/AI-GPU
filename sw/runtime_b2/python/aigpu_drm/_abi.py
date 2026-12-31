# SPDX-License-Identifier: Apache-2.0
"""Linux LP64 software DRM and host runtime ABI. Caller-owned snapshots."""

from __future__ import annotations

import ctypes as ct

I32 = ct.c_int32
U8 = ct.c_uint8
U16 = ct.c_uint16
U32 = ct.c_uint32
U64 = ct.c_uint64
Size = ct.c_size_t
Handle = U64
Data = ct.c_void_p
Name = ct.c_char * 64
Pointer = ct.POINTER


def fields(type_, names):
    return [(name, type_) for name in names.split()]


class Failure(ct.Structure):
    _fields_ = [("driver_errno", I32), ("completed", U64), ("guard", U64)]


class Header(ct.Structure):
    _fields_ = fields(U32, "version size flags reserved")


class Resources(ct.Structure):
    _fields_ = fields(U64, "clusters cache_banks channels queues local_bytes system_bytes")


class Link(ct.Structure):
    _fields_ = [
        *fields(U16, "vendor device"),
        *fields(U8, "revision max_generation max_width generation width"),
        ("reserved", U8 * 3),
        *fields(U16, "vectors active_vectors"),
    ]


class Query(ct.Structure):
    _fields_ = [
        ("header", Header),
        *fields(U64, "capabilities layout_revision"),
        ("link", Link), ("available", Resources),
        *fields(U32, "slices page_bytes max_contexts event_depth"),
    ]


class SliceSpec(ct.Structure):
    _fields_ = [("resources", Resources), *fields(U32, "owner_uid reserved")]


class Reservation(ct.Structure):
    _fields_ = fields(U64, "queues local_bytes system_bytes")


class Slice(ct.Structure):
    _fields_ = [
        ("header", Header), ("revision", U64), *fields(U32, "index operation"),
        ("spec", SliceSpec), ("used", Reservation), ("resets", U64),
        *fields(U32, "state contexts"),
    ]


class Snapshot(ct.Structure):
    _fields_ = [("device", Query), ("visible", U32), ("slices", Slice * 8)]


class Placement(ct.Structure):
    _fields_ = [
        *fields(U64, "revision minimum_queues local_bytes system_bytes"),
        *fields(U32, "queue_count slice"),
    ]


class Context(ct.Structure):
    _fields_ = [
        ("header", Header), *fields(U32, "operation reserved"),
        *fields(U64, "handle revision"), ("reservation", Reservation),
        *fields(U32, "slice state"),
    ]


class Event(ct.Structure):
    _fields_ = [
        ("header", Header), *fields(U32, "operation reserved"),
        *fields(U64, "cursor latest skipped sequence revision context value"),
        *fields(U32, "slice type"),
    ]


class Events(ct.Structure):
    _fields_ = [
        *fields(U64, "cursor skipped"), ("count", U32), ("records", Event * 64),
    ]


class Cleanup(ct.Structure):
    _fields_ = [*fields(U64, "leases objects mappings queues errors"), ("last_error", I32)]


class Statistics(ct.Structure):
    _fields_ = fields(U64, "host_read_bytes host_written_bytes resolved_system resolved_local "
                           "fallbacks programs failures sweeps attempts retired")


class Memory(ct.Structure):
    _fields_ = [
        ("header", Header),
        *fields(U64, "context revision local_bytes system_bytes virtual_bytes managed_bytes "
                     "max_managed_bytes max_object_bytes max_resident_bytes max_virtual_bytes "
                     "max_transfer_bytes read_bytes written_bytes fault_count migrated_bytes"),
        *fields(U32, "objects mappings table_pages reserved"),
    ]


class Mapping(ct.Structure):
    _fields_ = [*fields(U64, "address bytes object offset"), *fields(U32, "operation access")]


class Mappings(ct.Structure):
    _fields_ = [("memory", Memory), ("mappings", Mapping * 128)]


class Fault(ct.Structure):
    _fields_ = [
        ("header", Header), *fields(U64, "context ticket"), *fields(U32, "operation domain"),
        *fields(U64, "object page_offset address revision repeats"), *fields(U32, "access reserved"),
    ]


class Window(ct.Structure):
    _fields_ = [*fields(U64, "begin end alignment before after"), ("high", U32)]


class BufferObject(ct.Structure):
    _fields_ = [
        ("header", Header), *fields(U64, "context handle bytes"), *fields(U32, "operation domain"),
        *fields(U64, "version mapped_bytes"), *fields(U32, "access reserved"),
    ]


class View(ct.Structure):
    _fields_ = [
        ("object", BufferObject), *fields(Size, "offset bytes"), ("address", U64), ("mode", U32),
    ]


class Advice(ct.Structure):
    _fields_ = [("flags", U32), *fields(U8, "priority preferred"), ("reserved", U16)]


class ServicePolicy(ct.Structure):
    _fields_ = [
        ("oldest_through", U64), ("flags", U32), *fields(U8, "priority domain"), ("reserved", U16),
    ]


class Cache(ct.Structure):
    _fields_ = [
        ("header", Header),
        *fields(U64, "context stamp saved_bytes encoded_bytes saved_limit encoded_limit "
                     "resident_system resident_local retained_bytes evicted_bytes restored_bytes "
                     "discarded_bytes total_encoded reserved"),
    ]


class CacheStats(ct.Structure):
    _fields_ = [
        *fields(U64, "committed failed assigned_bytes evicted_bytes restored_bytes encoded_bytes "
                     "reclaimed_bytes deviations"),
        ("peak_pages", U32),
    ]


class HistoryInfo(ct.Structure):
    _fields_ = [*fields(U64, "cursor lost"), ("count", Size), ("saturated", U32)]


class ServiceRecord(ct.Structure):
    _fields_ = [
        *fields(U64, "sequence ticket object offset address transfer_bytes stored_bytes released_bytes"),
        *fields(U32, "access requests system local displaced restored deviations"),
        ("status", I32), ("automatic", U32),
    ]


class Pressure(ct.Structure):
    _fields_ = [
        ("oldest_through", U64), *fields(U32, "limit minimum flags"),
        *fields(U8, "priority domain"), ("reserved", U16),
    ]


class Range(ct.Structure):
    _fields_ = fields(U64, "object offset version")


class PageState(ct.Structure):
    _fields_ = [
        ("stamp", U64), ("advice", Advice), ("encoded", U32), *fields(U8, "domain marks saved reserved"),
    ]


class Victim(ct.Structure):
    _fields_ = [("range", Range), ("before", PageState), *fields(U32, "encoded reserved")]


class Trim(ct.Structure):
    _fields_ = [
        ("header", Header), ("context", U64), ("pressure", Pressure),
        *fields(U64, "stamp encoded_bytes"), *fields(U32, "count eligible"), ("victims", Victim * 32),
    ]


class Headroom(ct.Structure):
    _fields_ = [
        *fields(U64, "system_bytes local_bytes total_bytes"),
        *fields(U32, "eligible_system eligible_local"),
    ]


class Demand(ct.Structure):
    _fields_ = [("range", Range), ("before", PageState), *fields(U32, "access target")]


class Service(ct.Structure):
    _fields_ = [
        ("header", Header), *fields(U64, "context ticket"), ("policy", ServicePolicy),
        ("free", Headroom),
        *fields(U64, "stamp revision transfer_bytes evicted_bytes encoded_bytes restored_bytes reclaimed_bytes"),
        *fields(U32, "operation requests assigned_system assigned_local displaced deviations"),
        ("demand", Demand * 32), ("victims", Victim * 32),
    ]


class Progress(ct.Structure):
    _fields_ = fields(U64, "completed version")


class Eviction(ct.Structure):
    _fields_ = [("range", Progress), *fields(U64, "evicted_bytes encoded_bytes")]


class Page(ct.Structure):
    _fields_ = [
        *fields(U64, "object offset version"), ("bytes", Size), ("stamp", U64), ("location", U32),
        ("advice", Advice), *fields(U32, "encoded accessed dirty"),
    ]


class Reclaim(ct.Structure):
    _fields_ = [("oldest_through", U64), *fields(U32, "priority clean_only")]


class PageTotals(ct.Structure):
    _fields_ = [
        ("stamp", U64),
        *fields(Size, "pages logical_bytes local_bytes system_bytes saved_bytes encoded_bytes "
                      "absent_bytes accessed_bytes dirty_bytes retained_bytes eligible_bytes"),
    ]


class PageChanges(ct.Structure):
    _fields_ = [
        *fields(Size, "added removed unchanged changed version_changed stamp_changed advice_changed marks_changed"),
        ("transitions", (Size * 4) * 4),
    ]


class Instruction(ct.Structure):
    _fields_ = [
        *fields(U32, "operation lane"), *fields(Handle, "destination source"), ("value", U64),
        *fields(U32, "comparison scope"), *fields(Size, "dst_row dst_plane src_row src_plane row_bytes"),
        *fields(U32, "rows planes"),
    ]


class Budget(ct.Structure):
    _fields_ = [*fields(U32, "sweeps faults"), ("cookie", U64)]


class Cost(ct.Structure):
    _fields_ = [
        *fields(U64, "read_bytes written_bytes"), *fields(U32, "wire_bytes padded_bytes commands submissions"),
        ("lanes", U64),
    ]


class ReportInfo(ct.Structure):
    _fields_ = [
        ("status", I32), *fields(U32, "sweeps faults"),
        *fields(U64, "revision attempts completed read_bytes written_bytes"), ("lanes", Size),
    ]


class Inspect(ct.Structure):
    _fields_ = [
        ("header", Header),
        *fields(U64, "context queue sequence cookie revision arg0 arg1 arg2 attempts last_serial observed"),
        *fields(U32, "opcode state"), ("error", I32), ("has_observation", U32),
    ]


class Lane(ct.Structure):
    _fields_ = [
        *fields(U32, "lane commands"), *fields(U64, "attempts completed waits misses read_bytes written_bytes"),
        ("error", I32), ("has_head", U32), ("head", Inspect),
    ]


class PacketLimits(ct.Structure):
    _fields_ = fields(U32, "pages bytes commands")


class MoveCost(ct.Structure):
    _fields_ = [
        *fields(Size, "payload_bytes queue_read_bytes page_references"),
        *fields(U32, "peak_pages copies signals commands reverse"),
    ]


class Packet(ct.Structure):
    _fields_ = [
        ("signal", U32), *fields(Size, "destination_offset source_offset bytes"),
        *fields(U32, "source_pages destination_pages shared_pages pages"),
    ]


class BatchInfo(ct.Structure):
    _fields_ = [
        ("status", I32), *fields(Size, "programs complete retired"),
        *fields(U64, "service_count read_bytes written_bytes"), ("reports", Size),
    ]


class Binding(ct.Structure):
    _fields_ = [("name", Name), ("region", Handle), ("expected", U64)]


class ImageLimits(ct.Structure):
    _fields_ = fields(Size, "storage_bytes encoded_bytes bindings")


class RestoreOptions(ct.Structure):
    _fields_ = [*fields(U32, "storage policy readback"), ("relocate", Pointer(Window))]


class ImageInfo(ct.Structure):
    _fields_ = [
        ("checksum", U32),
        *fields(Size, "archive_bytes bindings mappings objects pages logical_bytes storage_bytes "
                      "virtual_bytes system_bytes local_bytes managed_bytes saved_bytes saved_encoded_bytes "
                      "absent_bytes encoded_bytes retained_bytes"),
    ]


class ImageView(ct.Structure):
    _fields_ = [
        ("name", Name), *fields(Size, "object offset bytes"), ("address", U64), ("mode", U32),
    ]


class ImageObject(ct.Structure):
    _fields_ = [*fields(U32, "domain sealed"), *fields(Size, "logical_bytes storage_bytes pages")]


class ImagePage(ct.Structure):
    _fields_ = [("location", U32), ("advice", Advice), ("encoded_bytes", Size)]


class DeltaInfo(ct.Structure):
    _fields_ = [
        *fields(U32, "base_checksum result_checksum"),
        *fields(Size, "archive_bytes modified_pages content_changed placement_changed advice_changed encoded_bytes"),
    ]


class Retention(ct.Structure):
    _fields_ = [*fields(Size, "bytes entries max_deltas"), ("image", ImageLimits)]


class Revision(ct.Structure):
    _fields_ = [*fields(U64, "number dependency"), ("checksum", U32), *fields(Size, "bytes expanded_bytes depth")]


class LogInfo(ct.Structure):
    _fields_ = [("latest", U64), *fields(Size, "retained_bytes entries")]


class ContextOptions(ct.Structure):
    _fields_ = fields(Size, "struct_size workers queue_capacity dependency_budget memory_limit "
                            "slab_size cache_limit staging_limit trace_capacity")


class Completion(ct.Structure):
    _fields_ = [*fields(U32, "status cause"), ("origin", U64)]


class Profile(ct.Structure):
    _fields_ = [
        *fields(U64, "context job stream queued_ns start_ns finish_ns"),
        *fields(Size, "bytes_read bytes_written dependency_count hazards"),
        *fields(U32, "worker priority"), ("completion", Completion),
        ("kind", ct.c_char * 32), ("label", ct.c_char * 257),
    ]


class GraphOptions(ct.Structure):
    _fields_ = [("struct_size", Size), *fields(U32, "infer_hazards reduce_transitive")]


class GraphStats(ct.Structure):
    _fields_ = [
        ("generation", U64),
        *fields(Size, "nodes roots sinks queue_slots declared_edges inferred_edges execution_edges levels "
                      "max_level_width distinct_allocations distinct_bytes read_bytes written_bytes max_staging_bytes"),
    ]


class Patch(ct.Structure):
    _fields_ = fields(Handle, "node command")


class PoolStats(ct.Structure):
    _fields_ = [
        *fields(Size, "live_buffers live_bytes reserved_bytes idle_bytes peak_live_bytes peak_reserved_bytes"),
        *fields(U64, "slab_allocations slab_evictions reused_buffers"),
    ]


class QueueStats(ct.Structure):
    _fields_ = [
        *fields(U64, "submitted succeeded failed cancelled skipped dropped_traces"),
        *fields(Size, "running outstanding peak_outstanding dependencies peak_dependencies"),
    ]


class BufferInfo(ct.Structure):
    _fields_ = [("allocation_id", U64), *fields(Size, "offset bytes"), ("active", U32)]


class StreamInfo(ct.Structure):
    _fields_ = [("id", U64), ("priority", U32)]


class Limits(ct.Structure):
    _fields_ = [
        *fields(U32, "sensors features"), *fields(I32, "warm_mc critical_mc"),
        *fields(U32, "hysteresis_mc power_limit_uw power_hysteresis_uw reserved"),
    ]


class Sample(ct.Structure):
    _fields_ = [
        *fields(U64, "sequence timestamp_ns"), ("valid", U32), ("temperature_mc", I32 * 4),
        *fields(U32, "power_uw fan_rpm vcore_mv clock_khz ecc unit index count syndrome"), ("row", U64),
    ]


class Quarantine(ct.Structure):
    _fields_ = [*fields(U64, "clusters cache_banks channels"), *fields(U32, "global reserved")]


class Observation(ct.Structure):
    _fields_ = [
        ("sample", Sample), ("quarantined", Quarantine),
        *fields(U64, "revision generation ticket gap"), *fields(U32, "warm critical power_alarm affected_slices"),
    ]


class Health(ct.Structure):
    _fields_ = [
        ("header", Header), ("limits", Limits), ("last", Observation), ("quarantined", Quarantine),
        *fields(U64, "revision generation corrected uncorrectable scrubbed poisoned recoveries read_errors"),
        ("source_status", I32), ("reserved", U32),
    ]
