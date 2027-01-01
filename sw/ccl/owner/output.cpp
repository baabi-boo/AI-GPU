// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cmath>

namespace aigpu::ccl::owner {

namespace {

void check(bool condition, const char* message) {
  require(condition, AIGPU_CCL_CORRUPT_MESSAGE, message);
}

void counters(const Shape& shape, const Plan& plan, const Receipt& report) {
  check(report.upload_bytes == plan.upload_bytes && report.download_bytes == plan.download_bytes,
        "owner transfer accounting disagrees with plan");
  if (report.backend == AIGPU_CCL_OWNER_SIMX) {
    check(report.block_threads && report.launches == report.pushes, "missing owner launch");
    auto blocks = (uint64_t{shape.queries} + report.block_threads - 1) / report.block_threads;
    check(report.issued_threads == blocks * report.block_threads * report.launches,
          "invalid owner dispatch geometry");
  } else {
    check(!report.launches && !report.issued_threads, "unexpected host launch counters");
  }
  check(report.pushes >= plan.minimum_pushes && report.pushes <= plan.scan_rows,
        "invalid number of submitted tiles");
}

void query(const Shape& shape, const Plan& plan, const Storage& storage, Receipt& report,
           uint32_t index, std::vector<uint32_t>& seen) {
  auto cursor = storage.cursors[index];
  auto bounds = storage.bounds[index];
  check(cursor.issue == abi::Issue::success && cursor.pushes == report.pushes,
        "missing or failed owner scan");
  check(cursor.first == bounds.first && cursor.stop == bounds.stop && cursor.next == bounds.stop,
        "owner scan did not consume its exclusions");
  uint32_t padding = shape.first <= shape.padding && shape.padding < shape.first + shape.owned;
  uint32_t eligible = shape.owned - padding - (bounds.stop - bounds.first);
  check(cursor.offered == eligible && cursor.count == std::min(eligible, plan.capacity)
          && cursor.replacements <= eligible - cursor.count, "invalid number of offered candidates");
  auto entries = storage.reply.data() + uint64_t{index} * plan.capacity;
  seen.clear();
  for (uint32_t i = 0; i < cursor.count; ++i) {
    const auto& item = entries[i];
    check(item.row >= shape.first && item.row < shape.first + shape.owned
            && item.row != shape.padding, "invalid global candidate row");
    check(std::isfinite(item.score), "non-finite ranking result");
    if (shape.metric == AIGPU_CCL_OWNER_COSINE) {
      check(std::abs(item.score) <= 1.0, "invalid cosine result");
    }
    if (i) {
      check(selection::stronger(entries[i - 1], item), "unordered owner candidates");
    }
    uint32_t row = static_cast<uint32_t>(item.row);
    if (bounds.first != bounds.stop) {
      auto ids = storage.exclusions.begin();
      check(!std::binary_search(ids + bounds.first, ids + bounds.stop, row),
            "excluded candidate in owner response");
    }
    seen.push_back(row);
  }
  std::sort(seen.begin(), seen.end());
  check(std::adjacent_find(seen.begin(), seen.end()) == seen.end(), "duplicate owner candidate");
  for (uint32_t i = cursor.count; i < plan.capacity; ++i) {
    check(entries[i].row == -1 && entries[i].score == selection::missing().score,
          "invalid unused candidate");
  }
  report.filtered += shape.owned - eligible;
  report.considered += eligible;
  report.replacements += cursor.replacements;
  report.selected += cursor.count;
}

} // namespace

void validate_result(const Shape& shape, const Plan& plan, const Storage& storage, Receipt& info) {
  counters(shape, plan, info);
  if (!plan.pairs) {
    info.filtered = uint64_t{shape.queries} * shape.owned;
    return;
  }
  std::vector<uint32_t> seen;
  seen.reserve(plan.capacity);
  for (uint32_t index = 0; index < shape.queries; ++index) {
    query(shape, plan, storage, info, index, seen);
  }
  info.products = info.considered * shape.width;
  if (shape.metric == AIGPU_CCL_OWNER_COSINE) {
    info.norm_products = info.products + uint64_t{shape.queries} * shape.width;
  }
  info.sentinels = plan.pairs - info.selected;
}

} // namespace aigpu::ccl::owner
