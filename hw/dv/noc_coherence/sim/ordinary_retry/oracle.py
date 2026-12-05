# SPDX-License-Identifier: Apache-2.0
"""Read only normalized, invented observations. Does not open or drive a DUT."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

SCHEMA = "aigpu.fabric-retry.invented-observations/1"
PROFILE = "two-ordered-shared-reads/fixture-v1"
ISSUE_LIMIT, RECOVERY_LIMIT, LAST_EDGE, QUIET_MIN = 8, 3, 16, 3
MAX_BYTES = 256 * 1024
CHANNELS = ("request", "fresh", "replay", "mux", "delivery")


class Rejected(ValueError):
    def __init__(self, code: str):
        super().__init__(code)


def need(ok, code):
    if not ok:
        raise Rejected(code)


def fields(obj, *names):
    need(type(obj) is dict and obj.keys() == set(names), "FIELDS")


def uint(value, maximum):
    need(type(value) is int and 0 <= value <= maximum, "UINT")
    return value


def flag(value):
    need(type(value) is bool, "BOOL")
    return value


def array(value, n, convert):
    need(type(value) is list and len(value) == n, "ARRAY_WIDTH")
    return tuple(convert(v) for v in value)


def hexword(value, digits):
    need(type(value) is str and re.fullmatch(f"[0-9a-f]{{{digits}}}", value) is not None,
         "HEX_WIDTH")
    return value


def words(value):
    return array(value, 8, lambda w: hexword(w, 16))


@dataclass(frozen=True)
class Key:
    die: int
    port: int
    txn: int
    addr: int
    mask: int


def key(value):
    fields(value, "die", "port", "txn", "addr", "mask")
    return Key(*(uint(value[k], cap) for k, cap in
                 (("die", 1), ("port", 3), ("txn", 255), ("addr", 2**48-1), ("mask", 3))))


# Fixed before the records. The fixture contains no override for order, data or bounds.
# Both watched GETS are issued on the same endpoint. Independent sink readback
# slots are indexed by this order, not by an input-supplied success marker.
ORDER = (Key(0, 1, 36, 0x5400, 3), Key(0, 1, 77, 0x5480, 3))
RETRY_TARGET = ORDER[0]
DATA = {
    ORDER[0]: ("8010203040506070", "192a3b4c5d6e7f80", "2100000000000002",
               "fedcba9876543210", "7777333311110004", "abcdef0123456705",
               "0000000000000006", "f000000000000007"),
    ORDER[1]: ("4041424344454647", "5152535455565758", "6263646566676869",
               "737475767778797a", "8485868788898a8b", "95969798999a9b9c",
               "a6a7a8a9aaabacad", "b7b8b9babbbcbdbe"),
}


@dataclass(frozen=True)
class Packet:
    key: Key
    src: int
    dst: int
    seq: int
    slot: int
    image: str           # normalized immutable watched 512-bit slot, not an RDI beat


def packet(obj):
    k = key(obj["key"])
    src, dst = uint(obj["src"], 1), uint(obj["dst"], 1)
    need(k in ORDER and (src, dst) == (1-k.die, k.die), "PACKET_IDENTITY")
    return Packet(k, src, dst, uint(obj["seq"], 255), uint(obj["slot"], 3),
                  hexword(obj["image"], 128))


def observe(obj, channel):
    # A non-null observation means valid. Ready false is an offer, never a transfer.
    if obj is None:
        return None, False
    if channel == "request":
        fields(obj, "ready", "key", "op")
        need(obj["op"] == "GETS", "REQUEST_TYPE")
        value = key(obj["key"])
    elif channel == "delivery":
        fields(obj, "ready", "key", "kind", "data")
        need(obj["kind"] == "DATA_S", "DELIVERY_TYPE")
        value = (key(obj["key"]), words(obj["data"]))
    else:
        fields(obj, "ready", "key", "src", "dst", "seq", "slot", "image")
        value = packet(obj)
    return value, flag(obj["ready"])


def accounting(obj):
    fields(obj, "pending", "retry_slots", "replay_active", "credits")
    pending = uint(obj["pending"], 2)
    slots = array(obj["retry_slots"], 2, lambda n: uint(n, 16))
    active = array(obj["replay_active"], 2, flag)
    credits = array(obj["credits"], 2, lambda row: array(row, 4, lambda n: uint(n, 16)))
    balanced = not any(slots) and not any(active) and credits == ((16,)*4,)*2
    return pending, balanced


def evaluate(doc):
    fields(doc, "schema", "profile", "rows")
    need(doc["schema"] == SCHEMA and doc["profile"] == PROFILE, "FIXTURE_SCHEMA")
    rows = doc["rows"]
    need(type(rows) is list and 1 <= len(rows) <= LAST_EDGE + 1, "TRACE_LENGTH")
    issued, originals, replayed, delivered = {}, {}, {}, {}
    seen_sequences, committed = set(), {}
    prior_seq, held_request, held_delivery, quiet = None, None, None, 0
    receipts = []

    for edge, row in enumerate(rows):
        try:
            fields(row, "edge", *CHANNELS, "committed", "accounting")
            need(uint(row["edge"], LAST_EDGE) == edge, "EDGE_CONTINUITY")
            samples = {c: observe(row[c], c) for c in CHANNELS}
            accepted = {c: value for c, (value, ready) in samples.items() if ready}
            pending, balanced = accounting(row["accounting"])
            no_offers = all(v is None for v, _ in samples.values())
            if edge == 0:
                need(no_offers and balanced and not pending, "BASELINE")
            for k, first in issued.items():
                if k not in delivered:
                    need(edge-first <= ISSUE_LIMIT, "ISSUE_DEADLINE")
                    if k in replayed:
                        need(edge-replayed[k][0] <= RECOVERY_LIMIT, "RECOVERY_DEADLINE")

            offered_request = samples["request"][0]
            if held_request is not None:
                need(held_request == offered_request, "HELD_REQUEST_CHANGED")
            held_request = offered_request if offered_request is not None and "request" not in accepted else None
            if "request" in accepted:
                k = accepted["request"]
                need(len(issued) < len(ORDER) and k == ORDER[len(issued)], "REQUEST_ORDER")
                issued[k] = edge

            # Distinct acquisition points: fresh-source or replay-source *and* common
            # post-selection acceptance. Status/replay intent cannot satisfy this.
            winners = [c for c in ("fresh", "replay") if c in accepted]
            need(len(winners) <= 1 and bool(winners) == ("mux" in accepted), "LINK_HANDSHAKE")
            if winners:
                side = winners[0]
                p = accepted[side]
                need(p == accepted["mux"], "LINK_DISAGREEMENT")
                k = p.key
                need(k in issued and issued[k] < edge, "LINK_CAUSALITY")
                if side == "fresh":
                    need(len(originals) < len(ORDER) and k == ORDER[len(originals)], "FRESH_ORDER")
                    token = (p.src, p.dst, p.seq)
                    need(token not in seen_sequences, "SEQUENCE_ALIAS")
                    need(prior_seq is None or p.seq == ((prior_seq+1) % 256), "SEQUENCE_ORDER")
                    seen_sequences.add(token)
                    prior_seq = p.seq
                    originals[k] = (edge, p)
                else:
                    need(k in originals and originals[k][0] < edge and k not in delivered,
                         "REPLAY_CAUSALITY")
                    need(p == originals[k][1], "REPLAY_MISMATCH")
                    replayed.setdefault(k, []).append(edge)

            offered = samples["delivery"][0]
            if held_delivery is not None:
                need(offered == held_delivery, "HELD_DELIVERY_CHANGED")
            held_delivery = offered if offered is not None and "delivery" not in accepted else None
            if "delivery" in accepted:
                k, data = accepted["delivery"]
                need(k not in delivered, "DUPLICATE_DELIVERY")
                need(len(delivered) < len(ORDER) and k == ORDER[len(delivered)], "DELIVERY_ORDER")
                need(k in originals and originals[k][0] < edge, "DELIVERY_CAUSALITY")
                if not delivered:
                    # The profile requires overlap strictly before the first retirement.
                    need(all(req in issued and issued[req] < edge for req in ORDER), "ISSUANCE_OVERLAP")
                # Nonzero separation is deliberate: do not assign cause and effect to
                # two simultaneous observations. Recovery must precede the credited grant.
                if k == RETRY_TARGET:
                    need(k in replayed and replayed[k][0] < edge, "TARGET_REPLAY_REQUIRED")
                need(k not in replayed or replayed[k][-1] < edge, "DELIVERY_REPLAY_OVERLAP")
                need(data == DATA[k], "DELIVERY_DATA")
                delivered[k], committed[k] = edge, DATA[k]
                receipts.append({"txn": k.txn, "issue": issued[k], "fresh": originals[k][0],
                                 "seq": originals[k][1].seq, "replay": list(replayed.get(k, ())),
                                 "delivery": edge, "issue_to_delivery": edge-issued[k],
                                 "first_replay_to_delivery": edge-replayed[k][0] if k in replayed else None})

            snapshots = array(row["committed"], len(ORDER), lambda w: None if w is None else words(w))
            need(snapshots == tuple(committed.get(k) for k in ORDER), "COMMITTED_READBACK")
            need(pending == len(issued)-len(delivered), "PENDING_LEDGER")
            quiet = quiet + 1 if len(delivered) == len(ORDER) and no_offers and balanced and not pending else 0
        except Rejected as exc:
            raise Rejected(f"edge {edge}: {exc}") from None

    need(len(issued) == len(delivered) == len(ORDER), "INCOMPLETE")
    need(held_request is None and held_delivery is None and quiet >= QUIET_MIN, "QUIET_TAIL")
    return {"verdict": "ACCEPTED_INVENTED_OBSERVATIONS_ONLY", "profile": PROFILE,
            "last_edge": len(rows)-1, "quiet_edges": quiet, "ordered_receipts": receipts,
            "checked_words_per_commit": 8, "native_evidence": False}


def reject_duplicate_keys(pairs):
    result = {}
    for k, v in pairs:
        need(k not in result, "DUPLICATE_FIELD")
        result[k] = v
    return result


def read_fixture(path):
    """Read only a bounded regular file through the descriptor we checked."""
    need(hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_NONBLOCK"), "PLATFORM_UNSUPPORTED")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode), "REGULAR_FILE_REQUIRED")
        need(st.st_size <= MAX_BYTES, "FILE_SIZE")
        with os.fdopen(fd, "rb", closefd=False) as source:
            raw = source.read(MAX_BYTES+1)
        need(len(raw) <= MAX_BYTES, "FILE_SIZE")
        return raw
    finally:
        os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path, help="one explicitly named invented observation JSON file")
    args = parser.parse_args(argv)
    try:
        raw = read_fixture(args.fixture)
        result = evaluate(json.loads(raw, object_pairs_hook=reject_duplicate_keys))
        result["input_sha256"] = hashlib.sha256(raw).hexdigest()
    except (ValueError, OSError, RecursionError) as exc:
        print(json.dumps({"verdict": "REJECTED", "reason": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
