# SPDX-License-Identifier: Apache-2.0
"""Small, artificial checker inputs. No simulator invocation or build evidence."""

from pathlib import Path
import runpy
import unittest


ROOT = Path(__file__).resolve().parents[2]
CHECK = runpy.run_path(str(ROOT / "sim/common/dxa_cold_kpair/test_dxa_cold_kpair_second_source_error_revoke.py"))

INSTALLED = ("100:0:0:161:0:1:1:0:576:768:0,100:1:0:193:0:1:1:0:576:768:0,"
             "103:0:1:161:0:0:0:0:0:0:1,106:1:1:193:0:0:0:0:0:0:1")
TAKEN = ",1002:0:0:156:0:0:0:0:0:0:0,1002:1:0:252:0:0:0:0:0:0:0"
SLOT_ONE = ",1005:1:1:252:1:0:0:0:0:0:4"
SLOT_ZERO = ",1005:0:1:156:1:0:0:0:0:0:4"
BOTH = SLOT_ONE + ",1008:0:1:156:1:0:0:0:0:0:4"
READ = ("DXA_COLD_KPAIR_SECOND_READ_FAILURE epoch=15 prepare_id=30 source_tag=12 paid_cycle=936 paid=1 "
        "timeout=0 quiet_tail_samples=64 read_status=5 installed=3 revoked=0 cleanup_fault=0 "
        "ownership_known=1 write_grant_live=1 tmem_live=1 reset_required=1\n")


def prefix(outcome, end, host, pending, fault, revoked, native):
    return (f"DXA_COLD_KPAIR_SIM outcome={outcome} cycles={end} commands={25 if native else 24} host_paid={host} "
            f"undrained={pending} timed_out={pending}\n"
            "DXA_COLD_KPAIR_SECOND_RESULT_READBACK tag=82\n"
            f"DXA_COLD_KPAIR_SECOND_SOURCE raw_installed=3 raw_revoked={revoked} fault={fault} "
            "close_cmd=0 close_paid=0 ack=0 closed=0\n"
            f"DXA_COLD_KPAIR_SECOND_SOURCE_CFG count={4 + native.count(',')} trace={INSTALLED}{native}\n"
            + READ)


BEFORE = prefix("device_failure", 1000, 17, 0, 0, 0, "").encode()
# Last edge, outstanding mask, revoked mask, native responses, stalls, typed
# offer and payment. A denied lane holds for 128 actual sample edges.
CASES = {
    "paid": (1084, 0, 3, BOTH, 5, 2, 1009, 11, 1020, 0),
    "cfg0": (1130, 1, 2, SLOT_ONE, 128, 2, 0, 0, 0, 0),
    "cfg1": (1130, 2, 1, SLOT_ZERO, 2, 128, 0, 0, 0, 0),
    "report": (1136, 0, 3, BOTH, 5, 2, 1009, 128, 0, 0),
    "final_fault": (1084, 0, 3, BOTH, 5, 2, 1009, 11, 1020, 1008),
    "held_fault": (1084, 0, 3, BOTH, 5, 2, 1009, 11, 1020, 1010),
}


def after(name):
    end, owed, revoked, responses, h0, h1, offer, held, paid, replay = CASES[name]
    result = "device_failure" if name == "paid" else "protocol_fault"
    data = prefix(result, end, 18 if paid else 17, int(not paid), int(bool(replay)), revoked, TAKEN + responses)
    if replay:
        data += (f"DXA_COLD_KPAIR_SECOND_READ_FAILURE_FAULT replay_cycle={replay} replay_tag=82 "
                 f"row_fault_cycle={replay + 1} owner_fault_cycle={replay + 2} late=1 "
                 "write_grant_live=0 write_revoked=0 tmem_live=1 reuse=0\n")
    data += ("DXA_COLD_KPAIR_SECOND_SOURCE_ERROR_REVOKE epoch=15 prepare_id=30 source_tag=12 "
             "install_tag=49569 revoke_tag=64668 read_status=5 cmd_cycle=1001 booked=3 "
             f"cfg_owed={owed} known=3 revoked={revoked} cleanup_fault={int(name == 'final_fault')} "
             f"protocol_fault={int(bool(replay))} cfg_held0={h0} cfg_held1={h1} offer_cycle={offer} "
             f"held={held} paid_cycle={paid} paid={int(bool(paid))} timeout={int(not paid)} "
             f"quiet_tail_samples={64 if paid else 0}\n")
    return data.encode()


class TestSourceErrorTrace(unittest.TestCase):
    def test_payments_and_observer_fault_timing(self):
        for name in CASES:
            with self.subTest(name=name):
                trace = after(name)
                proof = CHECK["terminal"](BEFORE, trace, name)
                rejected = CHECK["challenge"](BEFORE, trace, name, proof)
                self.assertEqual(len(rejected), len(set(rejected)))
                self.assertGreaterEqual(len(rejected), 26)

    def test_wrong_credit_and_scope(self):
        for name, field, changed in (
            ("paid", "host_paid=18", "host_paid=17"),
            ("paid", "close_paid=0", "close_paid=1020"),
            ("paid", "revoke_tag=64668", "revoke_tag=64796"),
            ("cfg0", "raw_revoked=2", "raw_revoked=3"),
            ("cfg1", "undrained=1", "undrained=0"),
            ("report", "cycles=1136", "cycles=1137"),
            ("report", "held=128", "held=127"),
            ("final_fault", "revoked=3 cleanup_fault=1", "revoked=3 cleanup_fault=0"),
            ("held_fault", "revoked=3 cleanup_fault=0", "revoked=3 cleanup_fault=1"),
            ("held_fault", "write_revoked=0", "write_revoked=1"),
            ("paid", "1008:0:1:156:1", "1008:0:1:156:0"),
        ):
            with self.subTest(name=name, field=field):
                observed = after(name)
                altered = observed.replace(field.encode(), changed.encode(), 1)
                self.assertNotEqual(observed, altered)
                with self.assertRaisesRegex(ValueError, "source payment"):
                    CHECK["terminal"](BEFORE, altered, name)

    def test_rejects_coupled_stale_install_and_premature_command(self):
        for key, new in ((b":161:", b":33:"), (b"paid_cycle=936", b"paid_cycle=937"),
                         (b"ownership_known=1", b"ownership_known=0")):
            with self.subTest(key=key):
                with self.assertRaisesRegex(ValueError, "P247|installation"):
                    CHECK["terminal"](BEFORE.replace(key, new), after("paid").replace(key, new), "paid")


if __name__ == "__main__":
    unittest.main()
