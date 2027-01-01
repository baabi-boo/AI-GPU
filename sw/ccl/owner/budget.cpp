// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::ccl::owner {

namespace {

void shape(bool condition, const char* message) {
  require(condition, AIGPU_CCL_INVALID_SHAPE, message);
}

void admit(bool condition, const char* message) {
  require(condition, AIGPU_CCL_RESOURCE_LIMIT, message);
}

void dimensions(const Shape& input) {
  argument(input.struct_size == sizeof(Shape), "wrong shape structure size");
  argument(!input.reserved, "reserved shape fields must be zero");
  require(input.metric == AIGPU_CCL_OWNER_DOT || input.metric == AIGPU_CCL_OWNER_COSINE,
          AIGPU_CCL_UNSUPPORTED, "owner scan supports dot and cosine");
  shape(input.rows && input.rows <= INT32_MAX, "expected 1..INT32_MAX global rows");
  shape(input.first <= input.rows && input.owned <= input.rows - input.first,
        "invalid owner row interval");
  shape(input.padding == AIGPU_CCL_OWNER_NO_PADDING || input.padding < input.rows,
        "padding row outside the catalog");
  shape(input.width && input.width <= INT32_MAX, "expected 1..INT32_MAX features");
  shape(input.tile && input.tile <= 1u << 20, "expected 1..1048576 rows per tile");
  shape(input.k && input.k <= 65536 && input.k <= input.rows, "invalid requested depth");
  shape(input.queries <= 1u << 24, "too many queries");
  shape(input.exclusions <= 1u << 27, "too many exclusions");
  uint64_t possible = input.rows - (input.padding < input.rows);
  shape(input.exclusions <= possible * input.queries, "more exclusions than query rows");
}

} // namespace

void validate(const Options& options) {
  argument(options.struct_size == sizeof(Options), "wrong owner options size");
  argument(!options.reserved, "reserved options fields must be zero");
  argument(options.host_bytes && options.host_bytes <= UINT64_C(1) << 32,
           "host budget must be in 1..2^32 bytes");
  argument(options.device_bytes <= UINT64_C(1) << 32, "device budget exceeds 4 GiB");
  argument(options.products && options.products <= UINT64_C(1) << 40,
           "product limit must be in 1..2^40");
  if (options.backend == AIGPU_CCL_OWNER_HOST) {
    argument(!options.image && !options.device_bytes && options.block_threads == 1,
             "host execution does not accept a device configuration");
    return;
  }
  require(options.backend == AIGPU_CCL_OWNER_SIMX
            && (aigpuCclOwnerBackends() & AIGPU_CCL_OWNER_SIMX),
          AIGPU_CCL_UNSUPPORTED, "requested owner backend is unavailable");
  argument(options.image && *options.image, "SimX execution requires a kernel image");
  argument(options.device_bytes, "SimX execution requires a device memory budget");
  argument(options.block_threads && options.block_threads <= 1024, "invalid SimX block size");
}

Plan estimate(const Options& options, const Shape& input, Layout layout) {
  dimensions(input);
  Plan plan{};
  bool padded = input.first <= input.padding && input.padding < input.first + input.owned;
  plan.capacity = std::min(input.k, input.owned - padded);
  plan.pairs = uint64_t{input.queries} * plan.capacity;
  if (!plan.pairs) {
    return plan;
  }

  auto rows = plan.scan_rows = input.owned;
  plan.maximum_tile = std::min(input.tile, rows);
  plan.minimum_pushes = (rows - 1) / plan.maximum_tile + 1;
  auto positions = uint64_t{input.queries} * rows;
  admit(positions <= options.products / input.width, "owner scan product limit exceeded");
  plan.products = positions * input.width;

  // Every size below is bounded by the product and dimension limits.
  auto values = uint64_t{input.queries} * input.width * layout.query_bytes();
  auto blocked = uint64_t{input.exclusions} * sizeof(uint32_t);
  auto cursors = uint64_t{input.queries} * sizeof(abi::Cursor);
  auto bounds = uint64_t{input.queries} * sizeof(Bounds);
  auto output = plan.pairs * sizeof(Pair);
  auto seen = uint64_t{plan.capacity} * sizeof(uint32_t);
  auto shared = values + blocked + cursors + output;
  auto staging = seen;
  if (options.backend == AIGPU_CCL_OWNER_SIMX) {
    auto tile = uint64_t{plan.maximum_tile} * input.width * layout.table_bytes();
    plan.device_bytes = shared + tile;
    plan.upload_bytes = values + blocked + cursors + uint64_t{rows} * input.width * layout.table_bytes();
    plan.download_bytes = cursors + output;
    // Each queue transfer completes before another staging vector
    // is acquired. Duplicate checks follow the final transfer.
    staging = std::max({staging, values, blocked, cursors, output, tile});
    admit(plan.device_bytes <= options.device_bytes, "owner device array budget exceeded");
  }
  plan.host_bytes = shared + bounds + staging;
  admit(plan.host_bytes <= options.host_bytes && plan.host_bytes <= PTRDIFF_MAX,
        "owner host array budget exceeded");
  return plan;
}

} // namespace aigpu::ccl::owner
