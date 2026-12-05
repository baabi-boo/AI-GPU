# SPDX-License-Identifier: Apache-2.0
"""Host-only regressions over detached invented records; never a simulator input."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import oracle as o


def fixture():
    return json.loads((HERE / "fixtures/ordered-retry.json").read_text())


def blank_after(doc, i, count=1):
    """Extend a mocked observation interval only; preserve independent snapshots."""
    for _ in range(count):
        row = deepcopy(doc["rows"][i])
        row.update({key: None for key in o.CHANNELS})
        row["accounting"]["replay_active"] = [False, False]
        doc["rows"].insert(i+1, row)
    renumber(doc)


def renumber(doc):
    for i, row in enumerate(doc["rows"]):
        row["edge"] = i


class PassiveTests(unittest.TestCase):
    def setUp(self):
        self.d = fixture()
        self.r = self.d["rows"]

    def reject(self, reason):
        with self.assertRaisesRegex(o.Rejected, reason):
            o.evaluate(self.d)

    def test_file_reader_rejects_directory(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(o.Rejected, "REGULAR_FILE_REQUIRED"):
                o.read_fixture(Path(d))

    def test_file_reader_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as d:
            alias = Path(d) / "fixture-alias.json"
            alias.symlink_to(HERE / "fixtures/ordered-retry.json")
            with self.assertRaises(OSError):
                o.read_fixture(alias)

    def test_fixture_accepted_with_two_inflight_and_sequence_wrap(self):
        report = o.evaluate(self.d)
        self.assertEqual(report["verdict"], "ACCEPTED_INVENTED_OBSERVATIONS_ONLY")
        self.assertIs(report["native_evidence"], False)
        self.assertEqual((report["last_edge"], report["quiet_edges"]), (11, 3))
        self.assertEqual(report["ordered_receipts"], [
            dict(txn=36, issue=1, fresh=2, seq=255, replay=[5], delivery=7,
                 issue_to_delivery=6, first_replay_to_delivery=2),
            dict(txn=77, issue=2, fresh=3, seq=0, replay=[], delivery=8,
                 issue_to_delivery=6, first_replay_to_delivery=None)])

    def test_offer_stalls_and_status_are_not_a_replay(self):
        self.r[5]["replay"]["ready"] = self.r[5]["mux"]["ready"] = False
        self.reject("TARGET_REPLAY_REQUIRED")

    def test_replay_of_neighbor_does_not_credit_required_transaction(self):
        for idx in (4, 5):
            for channel in ("replay", "mux"):
                self.r[idx][channel] = dict(self.r[3]["fresh"], ready=idx == 5)
        self.reject("TARGET_REPLAY_REQUIRED")

    def test_unpaired_replay_source_or_mux_rejected(self):
        for drop in ("replay", "mux"):
            with self.subTest(drop=drop):
                self.d = fixture()
                self.d["rows"][5][drop] = None
                self.reject("LINK_HANDSHAKE")

    def test_mutually_exclusive_sources(self):
        self.r[5]["fresh"] = deepcopy(self.r[5]["replay"])
        self.reject("LINK_HANDSHAKE")

    def test_source_ready_without_downstream_acceptance(self):
        self.r[5]["mux"]["ready"] = False
        self.reject("LINK_HANDSHAKE")

    def test_matching_external_packet_without_replay_qualification(self):
        self.r[5]["fresh"], self.r[5]["replay"] = self.r[5]["replay"], None
        self.reject("FRESH_ORDER")

    def test_two_independent_observation_points_must_agree(self):
        self.r[5]["mux"]["image"] = "ff" * 64
        self.reject("LINK_DISAGREEMENT")

    def test_original_replay_correspondence_not_only_sequence(self):
        for change, val in (("seq", 73), ("slot", 3), ("image", "0"*127+"1"),
                            ("key", deepcopy(self.r[3]["fresh"]["key"]))):
            with self.subTest(field=change):
                self.d = fixture()
                for channel in ("replay", "mux"):
                    self.d["rows"][5][channel][change] = val
                self.reject("REPLAY_MISMATCH")

    def test_wrong_direction(self):
        for channel in ("replay", "mux"):
            self.r[5][channel].update(src=0, dst=1)
        self.reject("PACKET_IDENTITY")

    def test_replay_without_earlier_original(self):
        self.r[2]["replay"], self.r[2]["fresh"] = self.r[2]["fresh"], None
        self.reject("REPLAY_CAUSALITY")

    def test_duplicate_or_skipped_fresh_sequence(self):
        for seq, code in ((255, "SEQUENCE_ALIAS"), (1, "SEQUENCE_ORDER")):
            with self.subTest(seq=seq):
                self.d = fixture()
                for channel in ("fresh", "mux"):
                    self.d["rows"][3][channel]["seq"] = seq
                self.reject(code)

    def test_stalled_request_not_counted_and_must_stay_identical(self):
        self.r[1]["request"]["ready"] = False
        self.r[1]["accounting"]["pending"] = 0
        self.reject("HELD_REQUEST_CHANGED")

    def test_wrong_or_duplicate_issue(self):
        for edge, source in ((1, 2), (2, 1)):
            with self.subTest(edge=edge):
                self.d = fixture()
                rows = self.d["rows"]
                rows[edge]["request"] = rows[source]["request"]
                self.reject("REQUEST_ORDER")

    def test_both_requests_accepted_before_first_retirement(self):
        # Preserve a complete, in-order ledger but move the second issue to the
        # first retirement edge or one edge later. Neither establishes overlap.
        for issue in (7, 8):
            with self.subTest(issue=issue):
                self.d = fixture()
                rows = self.d["rows"]
                second_request, rows[2]["request"] = rows[2]["request"], None
                second_fresh, rows[3]["fresh"] = rows[3]["fresh"], None
                second_mux, rows[3]["mux"] = rows[3]["mux"], None
                second_delivery, rows[8]["delivery"] = rows[8]["delivery"], None
                blank_after(self.d, 8, 2)
                rows[issue]["request"] = second_request
                rows[9]["fresh"], rows[9]["mux"] = second_fresh, second_mux
                rows[10]["delivery"] = second_delivery
                for edge in range(2, 10):
                    a = rows[edge]["accounting"]
                    slot_count = int(2 <= edge <= 6 or edge == 9)
                    a["retry_slots"][1] = slot_count
                    a["credits"][1][0] = 16 - slot_count
                    a["pending"] = int(edge < 7 or edge >= issue)
                    rows[edge]["committed"][1] = None
                self.reject("edge 7: ISSUANCE_OVERLAP")

    def test_reordering_or_misrouting_a_delivery(self):
        for field in ("txn", "die", "port", "addr", "mask"):
            with self.subTest(field=field):
                self.d = fixture()
                for i in (6, 7):
                    key = self.d["rows"][i]["delivery"]["key"]
                    key[field] = key[field] ^ 1
                self.reject("DELIVERY_ORDER")

    def test_valid_second_receipt_cannot_retire_first(self):
        for i in (6, 7):
            self.r[i]["delivery"] = dict(self.r[8]["delivery"], ready=(i == 7))
        self.reject("DELIVERY_ORDER")

    def test_duplicate_even_after_quiet_tail(self):
        blank_after(self.d, 11)
        self.r[12]["delivery"] = deepcopy(self.r[8]["delivery"])
        self.reject("DUPLICATE_DELIVERY")

    def test_offer_is_not_retirement(self):
        self.r[7]["delivery"]["ready"] = False
        self.reject("COMMITTED_READBACK")

    def test_stalled_delivery_cannot_change_or_disappear(self):
        for change in ("data", "absent"):
            with self.subTest(change=change):
                self.d = fixture()
                if change == "data":
                    self.d["rows"][6]["delivery"]["data"][5] = "0000000000000000"
                else:
                    self.d["rows"][7]["delivery"] = None
                self.reject("HELD_DELIVERY_CHANGED")

    def test_full_width_data_reference_independent_of_snapshot(self):
        self.r[8]["delivery"]["data"][7] = "0000000000000008"
        self.r[8]["committed"][1][7] = "0000000000000008"
        self.reject("DELIVERY_DATA")

    def test_every_previously_committed_lane_stays_stable_even_if_restored(self):
        for tx in (0, 1):
            for lane in range(8):
                with self.subTest(tx=tx, lane=lane):
                    self.d = fixture()
                    self.d["rows"][10]["committed"][tx][lane] = "ffffffffffffffff"
                    self.reject("COMMITTED_READBACK")

    def test_no_premature_snapshot(self):
        self.r[5]["committed"][0] = self.r[7]["committed"][0]
        self.reject("COMMITTED_READBACK")

    def test_issue_deadline_inclusive_then_plus_one(self):
        blank_after(self.d, 7, 2)
        self.assertEqual(o.evaluate(self.d)["ordered_receipts"][1]["issue_to_delivery"], 8)
        blank_after(self.d, 7)
        self.reject("ISSUE_DEADLINE")

    def test_recovery_deadline_inclusive_and_not_rearmed_by_second_replay(self):
        blank_after(self.d, 5)
        self.r[6]["replay"], self.r[6]["mux"] = deepcopy(self.r[5]["replay"]), deepcopy(self.r[5]["mux"])
        item = o.evaluate(self.d)["ordered_receipts"][0]
        self.assertEqual((item["replay"], item["first_replay_to_delivery"]), ([5, 6], 3))
        blank_after(self.d, 6)
        self.reject("RECOVERY_DEADLINE")

    def test_simultaneous_first_replay_and_delivery_do_not_establish_order(self):
        self.r[5]["replay"] = self.r[5]["mux"] = None
        for c in ("replay", "mux"):
            self.r[7][c] = dict(self.r[4][c], ready=True)
        self.reject("TARGET_REPLAY_REQUIRED")

    def test_final_edge_bound_inclusive_then_plus_one(self):
        blank_after(self.d, 11, 5)
        self.assertEqual(o.evaluate(self.d)["last_edge"], 16)
        blank_after(self.d, 11)
        self.reject("TRACE_LENGTH")

    def test_drain_includes_pending_both_link_directions_and_all_credits(self):
        for field, index in (("pending", None), ("retry_slots", 0), ("retry_slots", 1),
                             ("replay_active", 0), ("replay_active", 1),
                             *(("credits", (d, v)) for d in range(2) for v in range(4))):
            with self.subTest(field=field, index=index):
                self.d = fixture()
                a = self.d["rows"][-2]["accounting"]
                if field == "pending":
                    a[field] = 1
                    self.reject("PENDING_LEDGER")
                else:
                    if field == "credits":
                        a[field][index[0]][index[1]] = 15
                    else:
                        a[field][index] = True if field == "replay_active" else 1
                    self.reject("QUIET_TAIL")

    def test_trace_ends_before_all_receipts_or_tail(self):
        self.d["rows"] = self.r[:6]
        self.reject("INCOMPLETE")
        self.d["rows"] = self.r[:-1]
        self.reject("QUIET_TAIL")

    def test_missing_edge_even_in_otherwise_quiet_tail(self):
        self.r.pop(10)
        self.reject("EDGE_CONTINUITY")

    def test_exact_schema_and_json_types(self):
        self.d["profile"] = "ordinary-v2"
        self.reject("FIXTURE_SCHEMA")
        self.d = fixture()
        self.d["rows"][1]["request"]["ready"] = 1
        self.reject("BOOL")
        self.d = fixture()
        self.d["rows"][1]["edge"] = True
        self.reject("UINT")
        self.d = fixture()
        self.d["rows"][3]["approved_retry"] = True
        self.reject("FIELDS")
        with self.assertRaisesRegex(o.Rejected, "DUPLICATE_FIELD"):
            json.loads('{"edge": 1, "edge": 1}', object_pairs_hook=o.reject_duplicate_keys)


if __name__ == "__main__":
    unittest.main()
