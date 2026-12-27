# SPDX-License-Identifier: Apache-2.0
"""Validate the file runner's held transfers, physical beats and lifecycle records."""

import re

from . import require
from .wire import EPOCH, FIRST, PREPARE, SECOND, check_codeword

PAID = dict(accepted=1, paid=1, held=11, timeout=0)
QUIET = dict(phy_reads=0, phy_writes=0, phy_paid=0)
SCOPE = dict(epoch=SECOND.epoch, prepare_id=SECOND.prepare)
JOB = dict(**SCOPE, desc=SECOND.desc)
TAGS = dict(install_tag=SECOND.install, write_tag=SECOND.write, read_tag=SECOND.read,
            close_tag=SECOND.close)
SOURCE_TAG = 0xE3 ^ 0x40

# Even a row hit needs four edges to issue at the PHY, eight ticks in
# the file medium and four edges back through the controller and Guard.
MIN_GUARD_CYCLES = 4 + 8 + 4


def number(s):
    require(re.fullmatch(r"0|[1-9][0-9]{0,19}", s) and int(s) < 2**64,
            "invalid unsigned decimal in model diagnostics")
    return int(s)


def hexadecimal(s, width):
    require(len(s) == width and re.fullmatch("[0-9a-f]+", s), "invalid hex in model diagnostics")
    return bytes.fromhex(s)


class Events:
    def __init__(self, stderr):
        self.remaining = {}
        self.checked = {}
        require(stderr.endswith(b"\n"), "missing or truncated diagnostics")
        for line in stderr[:-1].decode("ascii").split("\n"):
            label, *fields = line.split(" ")
            prefix = "DXA_COLD_KPAIR_"
            name = label.removeprefix(prefix)
            require(label.startswith(prefix) and name not in self.remaining and fields,
                    f"unexpected or duplicate event {label}")
            entries = {}
            for field in fields:
                key, sep, value = field.partition("=")
                require(sep and key not in entries, f"missing or duplicate field in {label}")
                entries[key] = value
            self.remaining[name] = entries

    def take(self, name, *, inactive=False, **expected):
        fields = self.remaining.pop(name, None)
        require(fields and fields.keys() == expected.keys(), f"missing event or unexpected fields in {name}")
        result = {}
        for key, wanted in expected.items():
            value = fields[key]
            if inactive:
                wanted = 0
            if wanted is int:
                value = number(value)
            elif wanted is not str:
                require(value == str(wanted), f"unexpected {name}.{key}")
                value = wanted
            result[key] = value
        self.checked[name] = result
        return result


def fragments(base, size):
    beats = []
    while size:
        width = next(w for w in (8, 4, 2, 1) if size >= w and base % w == 0)
        beats.append(base // 64)
        size -= width
        base += width
    return beats


def _receipts(e, image):
    e.take("PAYLOAD", paid=1, held=11, epoch=EPOCH, descriptor=FIRST.desc,
           dst=FIRST.destination, export_tag=FIRST.write, verify_tag=FIRST.read)
    e.take("IMPORT", status=0, de_status=0, gzip_status=0, tmem_paid=3, rows=3)
    e.take("LEASE_CLOSE", paid=1, held=11, prepare_id=PREPARE, epoch=EPOCH, descriptor=FIRST.desc,
           status=0, stock_seen=3, live_payload_samples=12, boundary_live=1, early_departure=0, close_timeout=0)
    e.take("SOURCE_CLOSE", paid=1, held=11, boot_id=EPOCH, epoch=EPOCH,
           lease_boundary_live=1, early_departure=0, timeout=0)
    e.take("BOOT_REARM", **PAID, raw_paid=1, raw_boot_id=SECOND.epoch, boot_id=SECOND.epoch,
           committed=3, verified=3, early_blocked=12)
    e.take("SECOND_LEASE", paid=1, raw_paid=1, raw_prepare_id=SECOND.prepare, live=1, held=11,
           prepare_id=SECOND.prepare, status=0, stock_seen=3, alloc=0, query=0, timeout=0)
    e.take("SECOND_IMPORT", **PAID, epoch=SECOND.epoch, tag=SOURCE_TAG, status=0, tmem_paid=3,
           write_mask=0xFFFF, lease_live=1)
    e.take("SECOND_READBACK", **PAID, **SCOPE, tag=0x40, status=0, stock_paid=3,
           corrected=0, rows=image.hex())


def _verify_token(first, second):
    # The two-slot feed cannot span beats 9 and 11 concurrently. The
    # Guard serializes equal beats. Channel one therefore reuses slot 0.
    # Two boots write and verify both odd beats, then the second result
    # writes and reads beat 13. Each acceptance advances the generation.
    transfers = 2 * 2 * 2 + 2 + sum(beat & 1 for beat in first + second)
    return (transfers & 7) << 3


def _result(e, payload, failed, cycles, expected_token):
    writeback = e.take("SECOND_WRITEBACK", **PAID, epoch=SECOND.epoch, desc=SECOND.desc, status=0,
                       st_paid=1, st_status=0, mask=0xFF, tile=str)
    data = hexadecimal(writeback["tile"], 128)
    if not failed:
        require(payload == data, "framed second payload differs from the TMEM store")
    e.take("SECOND_RESULT_READBACK", **PAID, **JOB, tag=0x52, status=0, ld_paid=1,
           ld_status=0, ce=0, ue=0, row=data.hex())
    e.take("SECOND_RESULT_AUTH", **PAID, **JOB, tag=SECOND.install, status=0, cfg_paid=1, cfg_status=0)
    e.take("SECOND_WRITE_CLOSE_INSTALL", paid=1, status=0, tag=SECOND.install, enable=1,
           read=0, write=1, base=0x340, end=0x380)
    # The slot-wide error counter includes the *later* failed read.
    e.take("SECOND_RESULT_WRITE", **PAID, **JOB, tag=SECOND.write, dst=SECOND.destination, status=0,
           write_paid=1, write_status=0, primary_commits=1, second_accepted=1, second_commits=1,
           second_errors=int(failed))
    write = e.take("SECOND_RESULT_WRITE_PHY", beat=13, captured=1, paid_writes=1, paid_reads=1,
                   injected_write_errors=0, scope_probe=0, fault_retired=0, codeword=str)
    check_codeword(hexadecimal(write["codeword"], 144), data)
    e.take("SECOND_VERIFY_INSTALL", paid=1, status=0, tag=SECOND.read ^ 0x40, enable=1,
           read=1, write=0, base=0x340, end=0x380)
    read = e.take("SECOND_VERIFY_PHY", issued=1, paid=1, beat=13, lane=1, bank=0, row=0,
                  column=6, token=int, return_token=int, read_error=int(failed), accepted_reads=1,
                  paid_reads=1, committed_writes=1, injected_read_errors=int(failed),
                  codeword=bytes(72).hex() if failed else write["codeword"])
    require(read["token"] == read["return_token"] < 64, "unmatched second PHY response")
    require(read["token"] == expected_token, "unexpected second PHY token for submitted members")
    e.take("SECOND_VERIFY_REVOKE", paid=1, status=1, tag=SECOND.read ^ 0x20, enable=0,
           read=0, write=0, base=0, end=0)
    e.take("SECOND_RESULT_VERIFY", **PAID, **JOB, write_tag=SECOND.write, read_tag=SECOND.read,
           dst=SECOND.destination, status=int(failed), cfg_install_paid=1, read_paid=1, cfg_revoke_paid=1,
           read_status=5 if failed else 0, corrected=0, verified_bytes=0 if failed else 64,
           alias_denied=0, fault_retired=0, data="" if failed else data.hex())
    e.take("SECOND_WRITE_CLOSE_REVOKE", inactive=failed, paid=1, status=1, tag=SECOND.close, enable=0,
           read=0, write=0, base=0, end=0)
    close = e.take("SECOND_RESULT_WRITE_CLOSE", inactive=failed, **PAID, **JOB, **TAGS, **QUIET, base=0x340,
                   end=0x380, status=0, cfg_paid=1, cfg_status=1, fenced=1, closed=1, allocation_live=1,
                   fault_retired=0, probe=0, maintenance=int, host_packets=0)
    require(close["maintenance"] <= 2 * cycles, "impossible two-lane maintenance count")
    e.take("SECOND_HOST", inactive=failed, **PAID, **JOB, **TAGS, **QUIET, visible=1,
           dst=SECOND.destination, read_revoke_paid=1, write_revoke_paid=1, write_close_paid=1,
           allocation_live=1, replay_blocked=4, alias_denied=0, probe=0, fault_retired=0)
    e.take("SECOND_HOST_DATA", visible="" if failed else data.hex(), paid="" if failed else data.hex())


def _allocator(trace, retire):
    # Packed native req/rsp/entry use the fixed region 1, warp 2, 32 rows and 64 columns.
    request = (1 << 35) | (64 << 16) | (32 << 8) | 2
    response = (1 << 35) | (1 << 28) | (64 << 9)
    allocated = (1 << 56) | (1 << 50) | (64 << 31) | (32 << 23) | (2 << 16) | 3
    empty = (1 << 35) | (5 << 32) | (1 << 28)
    expected = ((1, int(retire), request | (int(retire) << 39), 0, 0, 0),
                (0, 0, 0, response, 0, 0),
                (1, 2, request, 0, 0, 0),
                (0, 0, 0, empty if retire else response, 1, 0 if retire else allocated))
    cycles = []
    for row, wanted in zip(trace.split(","), expected, strict=True):
        clock, *fields = row.split(":")
        require(fields == [format(x, base) for x, base in zip(wanted, "ddxxdx", strict=True)],
                "unexpected ALLOC/DEALLOC or QUERY transaction")
        cycles.append(number(clock))
    a, b, c, d = cycles
    require(a + 1 == b < c and c + 1 == d, "missing registered allocator replies")
    return a, d


def _retire(e, failed, cycles):
    e.take("SECOND_TMEM_LEASE_RETIRE", inactive=failed, **PAID, **JOB, **QUIET,
           region=1, owner=2, status=0, stock_seen=3, lower_paid=1, fenced=1,
           stock_empty=1, reuse=1, allocation_live=0, lease_confirmed=0, alias_denied=0,
           probe=0, fault_retired=0, repeat_retire_blocked=4, third_setup_blocked=4, third_host_blocked=4)
    observed = 0 if failed else int
    t = e.take("SECOND_TMEM_STOCK", first_host_cycle=int, setup_cmd_cycle=int, setup_paid_cycle=int,
               second_host_cycle=observed, retire_cmd_cycle=observed, lower_cmd_cycle=observed,
               lower_cmd_id=0 if failed else SECOND.prepare, lower_paid_cycle=observed,
               lower_rsp_id=0 if failed else SECOND.prepare, lower_status=0,
               lower_stock_seen=0 if failed else 3, public_paid_cycle=observed, reuse_cycle=observed,
               replay_probe_cycle=0, row_fault_cycle=0, replay_denied=0, replay_epoch=0,
               replay_prepare_id=0, replay_desc=0, replay_tag=0, fresh_cookie_ready=0, stale_cookie=0,
               stale_cookie_denied=0, native_lease_fault_samples=0, raw_access_samples=0,
               setup=str, retire="" if failed else str)
    start, finish = _allocator(t["setup"], False)
    require(0 < t["first_host_cycle"] < t["setup_cmd_cycle"] < start < finish
            < t["setup_paid_cycle"] <= cycles, "invalid second lease setup order")
    if not failed:
        start, finish = _allocator(t["retire"], True)
        require(t["setup_paid_cycle"] < t["second_host_cycle"] < t["retire_cmd_cycle"]
                < t["lower_cmd_cycle"] < start < finish < t["lower_paid_cycle"]
                < t["public_paid_cycle"] < t["reuse_cycle"] <= cycles,
                "second lease retired before an exact payment")
    return t


def _trace(event, width):
    rows = [tuple(map(number, line.split(":"))) for line in event["trace"].split(",")]
    require(event["count"] == len(rows) and all(len(r) == width and r[0] > 0 for r in rows)
            and all(a[:2] < b[:2] for a, b in zip(rows, rows[1:])),
            "duplicate lane edge or unordered native trace")
    return rows


CFG_TAGS = (0xa1, 0xc1)


def _cfg_schedule(rows, first, command, paid, held):
    # These are the pinned file runner's stalls, not a general CFG timeout.
    # Both sockets take the next edge. The runner holds both replies twice,
    # pays one, then holds the second twice. The typed report follows.
    edges = [(row[0] - command, row[1]) for row in rows]
    require(edges == [(1, 0), (1, 1), (4, first), (7, 1-first)] and paid == command + 8 + held,
            "wrong CFG payment order or timing")


def _permissions(rows, source, disable_report):
    # The pinned runner tries (0xa0+i, 0xc0+i) in order. The first job paid
    # install tag 0x9d and its 0xa0 revoke, so the first free pair uses i=1.
    require([(r[1], r[3]) for r in rows[:2]] == list(enumerate(CFG_TAGS)),
            "source install tags outside runner sequence")
    _cfg_schedule(rows[:4], 0, source["install_cmd"], source["install_paid"], source["install_held"])
    if disable_report is not None:
        _cfg_schedule(rows[4:], 1, *disable_report)
    classes = set()
    for lane in (0, 1):
        edges = [r for r in rows if r[1] == lane]
        require(len(edges) == (2 if disable_report is None else 4), "missing or extra source permission edge")
        take, paid = edges[:2]
        tag = take[3]
        require(take[2:] == (0, tag, 0, 1, 1, 0, 0x240, 0x300, 0)
                and paid[2:] == (1, tag, 0, 0, 0, 0, 0, 0, 1), "unpaid read-only source install")
        disable = tag ^ 0x3D
        classes.update((tag & 127, disable & 127))
        if disable_report is not None:
            take, paid = edges[2:]
            require(take[2:] == (0, disable, 0, 0, 0, 0, 0, 0, 0)
                    and paid[2:] == (1, disable, 1, 0, 0, 0, 0, 0, 4), "unpaid source disable")
    require(len(classes) == 4 and classes.isdisjoint({0, 0x35, 0x08, 0x62, 0x55, 0x15, 0x75, 0x52}),
            "source permission tag aliases a reserved class")
    return classes


def _guard(event, classes, source, last, beats, size):
    retired = [int.from_bytes(hexadecimal(event[f"retired{i}"], 64), "big") for i in range(2)]
    # The first two-slot feeder necessarily uses both lanes for a gzip member
    # and the stock export service leaves READ_TAG at its 0xd0 default.
    require(retired == [1 << 0xd0] * 2 and 0x50 not in classes, "wrong retired Guard tags or CFG alias")
    # Each lane chooses the first free class of its parity without wraparound.
    available = []
    for lane in range(2):
        free = [c + 128 for c in range(1 if lane else 2, 128, 2) if c != 0x50 and c not in classes]
        require(len(free) >= size//8 + 6, "source Guard class budget exhausted")
        available.append(iter(free))
    seen = [0, 0]
    pending = [None, None]
    requests = [[], []]
    last_admission = 0
    admissions, payments = {}, {}
    last_return = 0
    settled = {}
    for cycle, lane, response, tag, beat in _trace(event, 5):
        require(lane in (0, 1) and 128 <= tag < 256 and tag & 1 == lane
                and source["consume"] < cycle <= last, "invalid source transfer or lifetime")
        if response == 0:
            require(cycle > last_admission, "multiple requests admitted by the stock Guard on one edge")
            last_admission = cycle
            require(pending[lane] is None and tag == next(available[lane], None),
                    "unexpected source Guard tag or overlap")
            # One descriptor per edge, two fixed hops through idle
            # adapters and an otherwise idle eight-slot Guard. Dispatch
            # and response stalls happen after admission in this runner.
            position = len(admissions)
            require(lane == position % 2, "out-of-order source admission")
            admissions[position] = cycle
            pending[lane] = (tag, cycle, position)
            seen[lane] |= 1 << tag
            requests[lane].append(beat)
        else:
            debt = pending[lane]
            require(response == 1 and beat == 0 and debt and tag == debt[0] and cycle > debt[1],
                    "unmatched source Guard payment")
            require(cycle > last_return, "simultaneous stock source Guard payments")
            last_return = cycle
            physical = requests[lane][-1]
            if physical in settled:
                issue, paid = settled[physical]
                require(debt[1] > issue, "reordered source Guard beat payments")
                # A native reply releases the beat two edges before the
                # always-ready window pays. Dispatch waits for that release.
                require(cycle >= paid + MIN_GUARD_CYCLES - 2, "source Guard payments too close on the same beat")
            settled[physical] = debt[1], cycle
            payments[debt[2]] = cycle
            pending[lane] = None
    require(requests == [beats[::2], beats[1::2]] and pending == [None, None]
            and all(event[f"current{i}"] == f"{x:064x}" for i, x in enumerate(seen)),
            "unsettled source Guard ledger or incorrect lane beats")
    _serialize(admissions, payments, source["consume"], last, size)


def _serialize(admissions, payments, consume, last, size):
    # The file path starts with empty slots and an empty serializer.
    # A slot freed by a load takes one edge to reissue and two more
    # to reach the Guard. Its next admission reveals the load edge.
    end = 0
    for i in range(len(admissions)):
        require(payments[i] >= admissions[i] + MIN_GUARD_CYCLES, "source Guard payment before response selection")
        if i < 2:
            require(admissions[i] == consume + 3 + i,
                    "invalid source admission (early source slot allocation or late start)")
        # Follow descriptor order even if payments on different beats
        # arrive out of order. Only lower bounds exist for the final
        # two loads, since their slots are never reused.
        ready = max(end, payments[i] + 2)
        start = admissions[i + 2] - 3 if i + 2 < len(admissions) else ready
        require(start >= ready, "source serializer reused before the previous fragment drained or data arrived")
        require(i != 0 or start == ready, "delayed first source serializer load")
        width = next(w for w in (8, 4, 2, 1) if w <= size)
        end = start + width
        size -= width
    require(end <= last, "last byte precedes Guard serialization")


def _earliest_verify(source, feed):
    # Four serial reports precede the write. Verification also needs
    # the source handoff and two CFG transactions around its read.
    held = PAID["held"]
    earliest_write = feed["terminal_cycle"] + 4 * (held + 1) + 1
    write_cycles = 2 + MIN_GUARD_CYCLES + 2 + held
    verify_cycles = 4 + MIN_GUARD_CYCLES + 4 + held
    return max(source["handoff"], earliest_write + write_cycles + 1) + verify_cycles


def _windows(e, profile, failed, member, stock, cycles):
    observed = 0 if failed else int
    revoked = not failed or profile.error_revoke
    s = e.take("SECOND_SOURCE", **SCOPE, install_cmd=int, install_paid=int, install_held=11,
               source_tag=SOURCE_TAG, consume=int, handoff=int, close_cmd=observed, close_paid=observed,
               close_held=0 if failed else 11, ack=observed, closed=int(not failed), fault=0, timeout=0,
               raw_installed=3, raw_revoked=3 if revoked else 0, raw_rollback=0, close_phy_reads=0,
               close_phy_writes=0, close_phy_paid=0, quiet_tail_samples=0 if failed else 4)
    feed = e.take("SECOND_SOURCE_FEED", bytes=len(member), hex=member.hex(), last_cycle=int,
                  terminal_cycle=int, terminal_status=0, terminal_tag=SOURCE_TAG,
                  terminal_bytes=len(member), terminal_corrected=0)
    disable_report = None if failed else (s["close_cmd"], s["close_paid"], s["close_held"])
    # Without the optional error report the last clock is only an
    # upper bound. Success also pays the write close and the host.
    latest_verify = cycles
    if not failed:
        close_cycles = 5 + PAID["held"]
        host_cycles = 2 + PAID["held"]
        latest_verify = stock["second_host_cycle"] - close_cycles - host_cycles
    elif profile.failure:
        terminal = _failure(e, s)
        latest_verify = terminal["verify_cycle"]
        if profile.error_revoke:
            terminal = _error_revoke(e, terminal)
            disable_report = (terminal["cmd_cycle"], terminal["paid_cycle"], terminal["held"])
        require(cycles == terminal["paid_cycle"] + terminal["quiet_tail_samples"],
                "read failure did not end with the required quiet tail")
    require(latest_verify >= _earliest_verify(s, feed),
            "second verification payment before stock result transfer")
    cfg = e.take("SECOND_SOURCE_CFG", count=8 if revoked else 4, trace=str)
    classes = _permissions(_trace(cfg, 11), s, disable_report)
    beats = fragments(0x240, len(member))
    guard = e.take("SECOND_SOURCE_GUARD", count=2*len(beats), trace=str,
                   retired0=str, retired1=str, current0=str, current1=str)
    _guard(guard, classes, s, feed["last_cycle"], beats, len(member))
    e.take("SECOND_SOURCE_PHY", source_reads=len(beats), source_writes=0, source_paid=len(beats))
    # Installation settles, the serializer drains and the CFG selector
    # switches on distinct registered edges before the next observation.
    require(stock["setup_paid_cycle"] < s["install_cmd"] < s["install_paid"]
            and s["install_paid"] + 2 <= s["consume"] < feed["last_cycle"]
            and feed["last_cycle"] + 2 <= feed["terminal_cycle"]
            and feed["terminal_cycle"] + 2 <= s["handoff"] <= cycles,
            "invalid source admission or terminal order")
    if not failed:
        # REPORT payment enters SETTLE. ACK is sampled in SEALED on the
        # second edge, then the runner observes exactly four quiet edges.
        require(s["handoff"] < stock["second_host_cycle"] and stock["reuse_cycle"] < s["close_cmd"]
                and s["ack"] == s["close_paid"] + 2 and cycles == s["ack"] + s["quiet_tail_samples"],
                "wrong source close order, acknowledgement or quiet tail")


def _failure(e, source):
    f = e.take("SECOND_READ_FAILURE", **JOB, source_tag=SOURCE_TAG, write_tag=SECOND.write,
               read_tag=SECOND.read, dst=SECOND.destination, op=0, read_status=5,
               installed=source["raw_installed"], revoked=0,
               cfg_owed=0, guard_owed=0, verify_owed=0, data_fenced=1, read_revoked=1,
               write_grant_live=1, host_visible=0, tmem_live=1, reuse=0, reset_required=1,
               ownership_known=1, cleanup_fault=0, verify_cycle=int, offer_cycle=int,
               paid_cycle=int, held=11, paid=1, timeout=0, quiet_tail_samples=64)
    require(source["handoff"] < f["verify_cycle"] and f["offer_cycle"] == f["verify_cycle"] + 1
            and f["paid_cycle"] == f["offer_cycle"] + f["held"],
            "invalid second read failure reporting")
    return f


def _error_revoke(e, failure):
    # The diagnostic is paid and remains quiet before this separate command.
    # Only source grants change. Host visibility, TMEM retirement and reuse
    # must remain false through both the original and the error-side report.
    cmd = failure["paid_cycle"] + failure["quiet_tail_samples"] + 1
    tags = CFG_TAGS[0] | (CFG_TAGS[1] << 8)
    return e.take("SECOND_SOURCE_ERROR_REVOKE", **SCOPE, source_tag=SOURCE_TAG, install_tag=tags,
                  revoke_tag=tags ^ 0x3d3d, read_status=5, cmd_cycle=cmd, booked=3, cfg_owed=0,
                  known=3, revoked=3, cleanup_fault=0, protocol_fault=0, cfg_held0=5, cfg_held1=2,
                  offer_cycle=cmd+8, held=11, paid_cycle=cmd+19, paid=1, timeout=0, quiet_tail_samples=64)


def check_events(stderr, profile, members, second_image, payload, failed):
    e = Events(stderr)
    # Six verified boot reads, one verify per result, then one read per aligned fragment.
    first = fragments(0x25F, len(members[0]))
    second = fragments(0x240, len(members[1]))
    reads = 8 + len(first) + len(second)
    commands = 23 + int(profile.windows) + int(failed and profile.error_revoke)
    if not failed:
        commands += 2 + int(profile.retire) + int(profile.windows)
    summary = e.take("SIM", outcome="device_failure" if failed else "complete", cycles=int,
                     commands=commands, host_paid=commands - 7, phy_writes=8, phy_reads=reads,
                     phy_paid=reads + 8, media_idle=1, undrained=0, verified_bytes=0 if failed else 64,
                     write_closed=1, prepare_held=11, boot_held=11, verify_held=11, timed_out=0)
    cycles = summary["cycles"]
    # These serial jobs must transfer both full members, each through a
    # one-byte input. Neither PHY lane can complete twice on one cycle.
    require(max(12, sum(map(len, members))) <= cycles <= 20000 and summary["phy_paid"] <= 2 * cycles,
            "model cycles outside the file-runner budget")
    _receipts(e, second_image)
    _result(e, payload, failed, cycles, _verify_token(first, second))
    if profile.retire:
        stock = _retire(e, failed, cycles)
        if profile.windows:
            _windows(e, profile, failed, members[1], stock, cycles)
    require(not e.remaining, f"unexpected model records: {sorted(e.remaining)}")
    return e.checked
