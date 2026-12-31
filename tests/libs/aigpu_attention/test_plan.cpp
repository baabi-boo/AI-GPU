// SPDX-License-Identifier: Apache-2.0
#include "aigpu_flash/attention/launch.hpp"
#include "aigpu_flash/attention/plan.hpp"
#include "check.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <vector>

namespace {

using namespace aigpu::flash;
namespace api = aigpu::flash::attention;

size_t project(const Geometry& grid, Coordinate index, unsigned axes) {
  size_t b = axes & 4 ? index.batch : 0;
  size_t h = axes & 2 ? index.head : 0;
  size_t t = axes & 1 ? index.token : 0;
  size_t heads = axes & 2 ? grid.heads : 1;
  size_t tokens = axes & 1 ? grid.queries : 1;
  return b * (heads * tokens) + (grid.order == Order::head_major ? h * tokens + t : t * heads + h);
}

void coverage(const Geometry& grid, unsigned axes) {
  Broadcast map{axes};
  size_t combined = (axes & 1 ? grid.queries : 1) * (axes & 2 ? grid.heads : 1)
                  * (axes & 4 ? grid.batches : 1);
  REQUIRE(map.valid() && map.rows(grid) == combined);
  BiasScope scope;
  REQUIRE(bias_scope(map, scope) == Status::ok && projection(scope).axes == axes);
  Scoring scoring;
  scoring.scope = scope;
  REQUIRE(scoring.bias_rows(grid) == combined);
  std::vector<int> covered(grid.query_rows(), 0);
  Batch batch{grid, {}};
  for (size_t j = 0; j < combined; ++j) {
    Broadcast::Group group;
    REQUIRE(map.group(grid, j, group) == Status::ok);
    REQUIRE(group.size() * combined == grid.query_rows());
    size_t calls = 0;
    REQUIRE(map.visit(grid, j, [&](size_t row) {
      Query query;
      REQUIRE(batch.query(row, query) == Status::ok);
      REQUIRE(project(grid, query.index, axes) == j);
      REQUIRE(scoring.bias_row(grid, query) == j);
      REQUIRE(row < covered.size() && !covered[row]++);
      ++calls;
      return Status::ok;
    }) == Status::ok);
    REQUIRE(calls == group.size());
    calls = 0;
    REQUIRE(map.visit(grid, j, [&](size_t) {
      ++calls;
      return Status::rejected;
    }) == Status::rejected);
    REQUIRE(calls == 1);
  }
  REQUIRE(std::all_of(covered.begin(), covered.end(), [](int count) { return count == 1; }));
  Broadcast::Group block;
  REQUIRE(map.group(grid, combined, block) == Status::invalid_argument);
  REQUIRE(map.group({}, 0, block) == Status::invalid_shape);
}

void packing(const Geometry& grid, unsigned axes) {
  api::Bitmap bitmap;
  REQUIRE(api::Bitmap::plan(grid, {axes}, bitmap) == Status::ok);
  auto pitch = (grid.keys + 7) / 8;
  REQUIRE(bitmap.pitch() == pitch && bitmap.bytes() == grid.query_rows() * pitch);
  std::vector<uint8_t> input(bitmap.elements());
  std::vector<uint8_t> output(bitmap.bytes() + 1, 0xff);
  for (size_t i = 0; i < input.size(); ++i) {
    input[i] = (i * 7 + i / 8) % 11 < 6;
  }
  Span<const uint8_t> source{input.data(), input.size()};
  Span<uint8_t> packed{output.data(), output.size()};
  REQUIRE(bitmap.pack({input.data(), input.size() - 1}, packed) == Status::insufficient_storage);
  REQUIRE(bitmap.pack(source, {output.data(), bitmap.bytes() - 1}) == Status::insufficient_storage);
  std::vector<uint8_t> alias(std::max(input.size(), output.size()));
  REQUIRE(bitmap.pack({alias.data(), input.size()}, {alias.data(), output.size()}) == Status::overlap);
  uint8_t last = input.back();
  input.back() = 2;
  REQUIRE(bitmap.pack(source, packed) == Status::malformed);
  REQUIRE(std::all_of(output.begin(), output.end(), [](uint8_t byte) { return byte == 0xff; }));
  input.back() = last;
  REQUIRE(bitmap.pack(source, packed) == Status::ok);
  REQUIRE(output.back() == 0xff);
  for (size_t row = 0; row < grid.query_rows(); ++row) {
    auto key_row = project(grid, grid.query(row), axes);
    for (size_t col = 0; col < pitch * 8; ++col) {
      unsigned expected = col < grid.keys ? input[key_row * grid.keys + col] : 0;
      REQUIRE(((output[row * pitch + col / 8] >> (col % 8)) & 1u) == expected);
    }
  }
}

void projections() {
  Geometry grid{3, 5, 17, 4, 2, 7, 9};
  for (auto order : {Order::token_major, Order::head_major}) {
    grid.order = order;
    for (unsigned axes = 0; axes < 8; ++axes) {
      coverage(grid, axes);
      for (unsigned keys : {1, 7, 8, 9, 16, 17, 32, 33, 129}) {
        grid.keys = keys;
        packing(grid, axes);
      }
    }
  }
  BiasScope scope;
  REQUIRE(bias_scope({8}, scope) == Status::invalid_argument);
  REQUIRE(!projection(static_cast<BiasScope>(88)).valid());
  api::Bitmap bitmap;
  REQUIRE(bitmap.pack({}, {}) == Status::wrong_order);
  REQUIRE(api::Bitmap::plan({}, {}, bitmap) == Status::invalid_shape);
  REQUIRE(api::Bitmap::plan(grid, {8}, bitmap) == Status::invalid_argument);
  grid = {1, UINT32_MAX, UINT32_MAX, 1, 1, 1, 1};
  REQUIRE(api::Bitmap::plan(grid, {1}, bitmap) == Status::overflow);
}

aigpu_attn_shape shape() {
  aigpu_attn_shape settings{};
  settings.batches = 3;
  settings.queries = 2;
  settings.keys = 11;
  settings.heads = 4;
  settings.kv_heads = 2;
  settings.width = 9;
  settings.values = 7;
  settings.scale = .5f;
  settings.left = settings.right = UINT32_MAX;
  return settings;
}

void plan() {
  api::Plan request;
  Rules rules;
  REQUIRE(request.rules({}, {}, {}, {}, rules) == Status::wrong_order);
  auto settings = shape();
  REQUIRE(api::Plan::build(settings, request) == Status::ok);
  auto direct = request.sizes();
  REQUIRE(direct.device_bytes == direct.arena_bytes);
  REQUIRE(direct.query_elements == 216 && direct.key_elements == 594);
  REQUIRE(direct.value_elements == 462 && direct.output_elements == 168);
  REQUIRE(!direct.tape_bytes && !direct.split_bytes && !direct.metadata_bytes);
  api::Side side;
  REQUIRE(request.auxiliary().bind({}, side) == Status::ok);
  REQUIRE(request.rules(side, {}, {}, {}, rules) == Status::ok);
  REQUIRE(rules.validate() == Status::ok);
  REQUIRE(request.grid().order == Order::head_major);
  REQUIRE(request.rules(side, {}, {32, 16}, {}, rules) == Status::invalid_argument);
  REQUIRE(request.rules(side, {}, {}, {32, 16}, rules) == Status::invalid_argument);
  for (unsigned field : {AIGPU_ATTN_SEQUENCES, AIGPU_ATTN_BIAS, AIGPU_ATTN_SLOPES,
                         AIGPU_ATTN_HEAD_SCALES, AIGPU_ATTN_MASK, AIGPU_ATTN_KEEP}) {
    auto required = settings;
    required.flags = field;
    required.bias_axes = field == AIGPU_ATTN_BIAS ? 7 : 0;
    required.multiplier = field == AIGPU_ATTN_KEEP ? 1 : 0;
    REQUIRE(api::Plan::build(required, request) == Status::ok);
    REQUIRE(request.rules(side, {}, {}, {}, rules) == Status::invalid_argument);
  }
  settings.order = AIGPU_ATTN_TOKEN_MAJOR;
  settings.flags = AIGPU_ATTN_LOGSUMEXP;
  REQUIRE(api::Plan::build(settings, request) == Status::ok);
  REQUIRE(request.sizes().tape_bytes == 24 * sizeof(Record));
  settings.flags = 1023;
  settings.gradients = 63;
  settings.multiplier = 1.5;
  settings.bias_axes = 7;
  settings.keep_axes = 2;
  settings.mask_axes = 5;
  settings.positions = 28;
  settings.first_position = 1;
  settings.first_feature = 3;
  settings.rotary_features = 6;
  settings.pairing = 1;
  settings.query_block = 1;
  settings.key_block = 3;
  settings.block_scope = 3;
  settings.block_entries = 13;
  settings.partitions = 7;
  REQUIRE(api::Plan::build(settings, request) == Status::ok);
  REQUIRE(request.grid().order == Order::token_major);
  auto sizes = request.sizes();
  REQUIRE(sizes.bias_elements == 24 * 11 && sizes.mask_elements == 6 * 11 && sizes.keep_elements == 4 * 11);
  REQUIRE(sizes.rotary_elements == 28 * 6 && sizes.offset_elements == 25);
  REQUIRE(sizes.device_bytes == sizes.arena_bytes + sizes.metadata_bytes + sizes.tape_bytes + sizes.split_bytes);
  REQUIRE(sizes.metadata_bytes == 3 * 16 + 28 * 24 + (13 + 25) * 4 + 24 * 2 * 2);
  REQUIRE(sizes.tape_bytes == 24 * (80 + 56) + 4 * 56 && sizes.split_bytes == 24 * 7 * (80 + 7 * 8));
  REQUIRE(request.auxiliary().bind({32, sizes.metadata_bytes - 1}, side) == Status::insufficient_storage);
  REQUIRE(request.auxiliary().bind({33, sizes.metadata_bytes}, side) == Status::misaligned);
  REQUIRE(request.auxiliary().bind({32, sizes.metadata_bytes}, side) == Status::ok);
  REQUIRE(side.sequences.bytes == 48 && side.rotary.bytes == 28 * 24);
  REQUIRE(side.offsets.bytes == 100 && side.columns.bytes == 52);
  REQUIRE(side.mask.bytes == 48 && side.keep.bytes == 48);
  REQUIRE(side.keep.address + side.keep.bytes == 32 + sizes.metadata_bytes);
  settings.rotary_features = 5;
  REQUIRE(api::Plan::build(settings, request) == Status::invalid_shape);
  REQUIRE(request.shape().rotary_features == 6 && request.sizes().device_bytes == sizes.device_bytes);
  api::Engine engine;
  auto shortfall = api::run(engine, sizes.device_bytes - 1, request.shape(), {});
  REQUIRE(shortfall.status == Status::insufficient_storage);
  REQUIRE(shortfall.stage == aigpu::blas::device::Stage::allocate);
}

void invalid_shapes() {
  auto base = shape();
  auto rejects = [](const aigpu_attn_shape& shape) {
    aigpu_attn_sizes sizes{};
    sizes.query_rows = 42;
    REQUIRE(!api::requirements(shape, sizes).success());
    REQUIRE(sizes.query_rows == 42 && sizes.device_bytes == 0);
  };
  auto bad = [&](auto member, auto value) {
    auto shape = base;
    shape.*member = value;
    rejects(shape);
  };
  bad(&aigpu_attn_shape::batches, 0);
  bad(&aigpu_attn_shape::kv_heads, 3);
  bad(&aigpu_attn_shape::order, 2);
  bad(&aigpu_attn_shape::reserved, 1);
  bad(&aigpu_attn_shape::partitions, 12);
  bad(&aigpu_attn_shape::scale, NAN);
  bad(&aigpu_attn_shape::cap, -1.f);
  bad(&aigpu_attn_shape::multiplier, .5f);
  bad(&aigpu_attn_shape::sinks, 12);
  bad(&aigpu_attn_shape::bias_axes, 1);
  bad(&aigpu_attn_shape::mask_axes, 8);
  bad(&aigpu_attn_shape::keep_axes, 2);
  bad(&aigpu_attn_shape::query_block, 1);
  bad(&aigpu_attn_shape::key_block, 1);
  bad(&aigpu_attn_shape::block_entries, 1);
  bad(&aigpu_attn_shape::first_position, 1);
  bad(&aigpu_attn_shape::pairing, 1);
  bad(&aigpu_attn_shape::positions, 2);
  for (auto flag : {8, 256, 512, 1024}) {
    bad(&aigpu_attn_shape::flags, flag);
  }
  for (auto group : {8, 16, 64}) {
    bad(&aigpu_attn_shape::gradients, group);
  }
  base.query_block = base.key_block = 1;
  bad(&aigpu_attn_shape::block_scope, 4);
  bad(&aigpu_attn_shape::block_entries, 23);
  base = shape();
  base.first_feature = 1;
  base.rotary_features = 8;
  base.positions = base.keys;
  bad(&aigpu_attn_shape::pairing, 2);
  bad(&aigpu_attn_shape::positions, 10);
  bad(&aigpu_attn_shape::first_position, 1);
  bad(&aigpu_attn_shape::rotary_features, 10);
  bad(&aigpu_attn_shape::rotary_features, 7);
}

} // namespace

int main() {
  projections();
  plan();
  invalid_shapes();
  return check::done("attention projections, mask packing and allocation bounds");
}
