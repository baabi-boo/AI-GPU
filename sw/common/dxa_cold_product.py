# SPDX-License-Identifier: Apache-2.0
"""Host-side compilation roles for the experimental cold K-pair composition."""

from pathlib import Path


CPP_UNITS = (
    Path("sw/runtime/common/dxa_cold_kpair_client.cpp"),
    Path("sim/common/dxa_cold_kpair/dxa_cold_kpair_sim_runner.cpp"),
    Path("sim/common/dxa_cold_kpair/dxa_cold_kpair_sim_main.cpp"),
    Path("sim/common/dxa_guarded/dxa_hbm_phy_media.cpp"),
)
CLIENT_INCLUDE = Path("sw/runtime/include")

# Verilator 5.050 inputs reported by the translated product. Paths are
# relative to its installation prefix. The DE fixtures pin these independently.
VERILATOR_INPUTS = {
    "bin/verilator_bin": "40a25f2221a514b53ccf4f1ca459f3b9f3060cb0bafd1d8b8f41016664c90586",
    "share/verilator/include/verilated_std.sv": "1872ad8e8a22c658b652850ef2557669a1b7909684089691d5447cbf4bbacf94",
    "share/verilator/include/verilated_std_waiver.vlt": "1f277392ff57efb247d3727265e162eed0459d068757bca49d743105916b7ce8",
}
