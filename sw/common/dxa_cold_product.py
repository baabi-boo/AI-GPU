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
