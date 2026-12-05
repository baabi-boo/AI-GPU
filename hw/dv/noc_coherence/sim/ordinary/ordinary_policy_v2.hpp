// SPDX-License-Identifier: Apache-2.0
// Predeclared ordinary observation limits, generated from pinned policy.
#pragma once
namespace ordinary_policy_v2 {
inline constexpr unsigned final_grant_to_drain = 220;
inline constexpr unsigned max_final_measured_edge = 2248;
inline constexpr unsigned max_post_drain_quiet = 8;
inline constexpr unsigned min_post_drain_quiet = 4;
inline constexpr unsigned phase_to_final_grant = 600;
inline constexpr unsigned setup_edges = 220;
inline constexpr unsigned start_to_store_a = 600;
inline constexpr unsigned store_a_to_store_b = 600;
inline constexpr unsigned store_b_to_phase = 220;
inline constexpr unsigned training_edges = 220;
static_assert(start_to_store_a + store_a_to_store_b + store_b_to_phase + phase_to_final_grant + final_grant_to_drain + max_post_drain_quiet == max_final_measured_edge);
}
