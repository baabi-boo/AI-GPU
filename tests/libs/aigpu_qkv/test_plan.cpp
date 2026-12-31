// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/qkv/launch.hpp"
#include "aigpu_dnn/qkv/plan.hpp"
#include "tensor_fixture.hpp"

#include <cstring>
#include <limits>

namespace {

using namespace tensor_fixture;
namespace p = aigpu::dnn::qkv;
using p::Stream;

p::Configuration example() {
  p::Configuration c{};
  c.batches = 2;
  c.tokens = 3;
  c.heads = 6;
  c.kv_heads = 2;
  c.width = 7;
  c.values = 5;
  c.normalization = AIGPU_QKV_LAYER;
  c.epsilon = 1.e-5f;
  c.rotary_features = 4;
  c.first_feature = 1;
  c.first_position = 9;
  c.positions = 5;
  return c;
}

void geometry() {
  for (uint32_t order : {AIGPU_ATTN_HEAD_MAJOR, AIGPU_ATTN_TOKEN_MAJOR}) {
    for (uint32_t grouping : {0U, uint32_t(AIGPU_QKV_GROUPED)}) {
      for (uint32_t heads : {2U, 4U, 6U, 10U}) {
        auto c = example();
        c.heads = heads;
        c.order = order;
        c.flags = grouping;
        p::Geometry g{c};
        REQUIRE(g.check() == Status::ok);
        std::vector<unsigned> packed(g.input_cells());
        std::vector<unsigned> outputs(g.input_cells());
        std::vector<unsigned> records(g.records());
        for (size_t i = 0; i < g.tasks(); ++i) {
          p::Head row;
          REQUIRE(g.head(i, row) == Status::ok);
          REQUIRE(row.token < g.tokens() && row.head < g.heads(row.stream));
          auto start = g.start(row);
          auto result = g.output_start(row);
          size_t output_base = row.stream == Stream::query ? 0 : g.elements(Stream::query);
          if (row.stream == Stream::value) {
            output_base += g.elements(Stream::key);
          } else {
            REQUIRE(!records.at(g.record(row))++);
          }
          for (size_t col = 0; col < g.width(row.stream); ++col) {
            REQUIRE(!packed.at(start + col)++);
            REQUIRE(!outputs.at(output_base + result + col)++);
            p::Feature f;
            REQUIRE(g.feature((start + col) % g.channels(), f) == Status::ok);
            REQUIRE(f.row.stream == row.stream && f.row.head == row.head);
            REQUIRE(f.column == col);
          }
        }
        REQUIRE(std::count(packed.begin(), packed.end(), 0) == 0);
        REQUIRE(std::count(records.begin(), records.end(), 0) == 0);
        REQUIRE(std::count(outputs.begin(), outputs.end(), 0) == 0);
        p::Head row;
        p::Feature feature;
        REQUIRE(g.head(g.tasks(), row) == Status::invalid_argument);
        REQUIRE(g.feature(g.channels(), feature) == Status::invalid_argument);
      }
    }
  }
}

void planning() {
  auto c = example();
  c.flags = AIGPU_QKV_ENABLED | AIGPU_QKV_POSITION_IDS | AIGPU_QKV_PER_HEAD | AIGPU_QKV_Q_GAIN
          | AIGPU_QKV_K_BIAS | AIGPU_QKV_RESIDUAL | AIGPU_QKV_BIAS;
  c.gradients = AIGPU_QKV_D_Q_GAIN | AIGPU_QKV_D_RESIDUAL | AIGPU_QKV_D_BIAS | AIGPU_QKV_D_ROTARY;
  p::Plan plan;
  p::Storage storage;
  REQUIRE(plan.device({}, storage) == Status::wrong_order);
  REQUIRE(p::Plan::build(c, plan) == Status::ok);
  const auto sizes = plan.sizes();
  REQUIRE(sizes.query_parameters == 42 && sizes.key_parameters == 14);
  REQUIRE(sizes.input == 396 && sizes.query == 252 && sizes.key == 84 && sizes.value == 60);
  REQUIRE(sizes.rotary == 20 && sizes.channels == 66);
  REQUIRE(sizes.workspace_bytes == (64 + 56) * 48 + 4 * (6 + 6));
  REQUIRE(sizes.planning_bytes == sizes.workspace_bytes + 80);
  REQUIRE(sizes.staging_bytes == (396 + 396 + 66 + 42 + 20) * 4);
  REQUIRE(plan.section(p::DInput).bytes == 0 && plan.section(p::DKBias).bytes == 0);
  Buffer buffer{65536, sizes.device_bytes};
  REQUIRE(plan.device(buffer, storage) == Status::ok);
  size_t offset = 0;
  for (size_t i = 0; i < p::Slots; ++i) {
    auto part = plan.section(i);
    REQUIRE(part.offset == offset && part.bytes == storage.planes[i].bytes);
    REQUIRE(!(part.offset % p::alignment(i)));
    if (part.bytes) {
      REQUIRE(storage.planes[i].address == buffer.address + offset);
    }
    offset += part.bytes;
  }
  REQUIRE(offset == sizes.device_bytes);
  REQUIRE(storage.check() == Status::ok);
  REQUIRE(p::HeadPass{storage, 1}.check() == Status::ok);
  REQUIRE(p::HeadPass{storage, 3}.check() == Status::invalid_argument);
  storage.planes[p::Permutation] = storage.planes[p::Input];
  REQUIRE(storage.check() == Status::overlap);
  ++buffer.address;
  REQUIRE(plan.device(buffer, storage) == Status::misaligned);
  --buffer.address;
  --buffer.bytes;
  REQUIRE(plan.device(buffer, storage) == Status::insufficient_storage);
  aigpu::blas::device::Engine closed;
  auto failure = p::native::run(closed, buffer.bytes, c, {});
  REQUIRE(failure.status == Status::insufficient_storage);
  REQUIRE(failure.stage == aigpu::blas::device::Stage::allocate);
  Buffer output;
  REQUIRE(plan.result_slice(p::Input, buffer, output) == Status::invalid_argument);
  REQUIRE(plan.result_slice(p::DInput, buffer, output) == Status::invalid_argument);
  REQUIRE(plan.result_slice(p::DResidual, buffer, output) == Status::ok);
  REQUIRE(output.address == buffer.address + sizes.input * 4);
  p::Binding binding;
  REQUIRE(binding.publish(buffer) == Status::wrong_order);
  REQUIRE(p::Binding::connect({}, {}, binding) == Status::wrong_order);
  auto malformed = [&](auto edit) {
    auto other = c;
    edit(other);
    REQUIRE(p::Plan::build(other, plan) != Status::ok);
    auto current = plan.sizes();
    REQUIRE(!std::memcmp(&current, &sizes, sizeof(sizes)));
  };
  malformed([](auto& x) { x.flags |= 1u << 31; });
  malformed([](auto& x) { x.gradients |= AIGPU_QKV_D_Q_BIAS; });
  malformed([](auto& x) { x.gradients |= AIGPU_QKV_D_K_GAIN; });
  malformed([](auto& x) { x.reserved = 1; });
  malformed([](auto& x) { x.order = 2; });
  malformed([](auto& x) { x.normalization = 3; });
  malformed([](auto& x) { x.pairing = 2; });
  malformed([](auto& x) { x.batches = 0; });
  malformed([](auto& x) { x.heads = 3; });
  malformed([](auto& x) { x.kv_heads = 0; });
  malformed([](auto& x) { x.width = 2; });
  malformed([](auto& x) { x.epsilon = 0; });
  malformed([](auto& x) { x.epsilon = INFINITY; });
  malformed([](auto& x) { x.first_position = UINT32_MAX; });
  malformed([](auto& x) { x.rotary_features = 3; });
  malformed([](auto& x) { x.rotary_features = 0; });
  malformed([](auto& x) { x.positions = 0; });
  malformed([](auto& x) { x.batches = x.tokens = UINT32_MAX; });
  malformed([](auto& x) { x.width = x.heads = UINT32_MAX - 1; });
}

void reverse_index() {
  auto c = example();
  c.flags = AIGPU_QKV_ENABLED | AIGPU_QKV_POSITION_IDS;
  c.gradients = AIGPU_QKV_D_ROTARY;
  p::Plan plan;
  REQUIRE(p::Plan::build(c, plan) == Status::ok);
  std::vector<uint32_t> starts(c.positions + 1);
  std::vector<uint32_t> order(6);
  std::vector<uint32_t> ids{11, 10, 11, UINT32_MAX, 13, 11};
  std::vector<uint8_t> mask{1, 1, 1, 0, 1, 1};
  p::Storage storage;
  std::vector<uint64_t> bytes(ceil_div(plan.sizes().device_bytes, 8));
  REQUIRE(plan.device(location(bytes), storage) == Status::ok);
  storage.planes[p::Starts] = location(starts);
  storage.planes[p::Permutation] = location(order);
  storage.planes[p::Positions] = location(ids);
  storage.planes[p::Enabled] = location(mask);
  p::PositionIndex index;
  REQUIRE(index.validate() == Status::wrong_order);
  REQUIRE(index.build() == Status::wrong_order);
  auto visit = [](uint32_t) { return Status::ok; };
  REQUIRE(index.visit(0, visit) == Status::wrong_order);
  REQUIRE(p::PositionIndex::open(storage, index) == Status::ok);
  REQUIRE(index.build() == Status::ok);
  REQUIRE(starts == std::vector<uint32_t>({0, 0, 1, 4, 4, 5}));
  REQUIRE(order == std::vector<uint32_t>({1, 0, 2, 5, 4, UINT32_MAX}));
  REQUIRE(index.visit(5, visit) == Status::invalid_argument);
  REQUIRE(index.visit(2, [](uint32_t) { return Status::rejected; }) == Status::rejected);
  order[2] = 5;
  REQUIRE(index.validate() == Status::malformed);
  REQUIRE(index.build() == Status::ok);
  starts[2] = 5;
  REQUIRE(index.visit(2, visit) == Status::malformed);
  REQUIRE(index.build() == Status::ok);
  ids[1] = 8;
  REQUIRE(index.build() == Status::invalid_argument);
  ids[1] = 9;
  mask[3] = 2;
  REQUIRE(index.build() == Status::malformed);
  mask[3] = 0;
  REQUIRE(index.build() == Status::ok);
  storage.planes[p::Permutation].bytes--;
  REQUIRE(p::PositionIndex::open(storage, index) == Status::insufficient_storage);
  REQUIRE(index.validate() == Status::ok);
}

void sensitivity() {
  p::Configuration c{};
  c.batches = c.tokens = c.heads = c.kv_heads = c.values = 1;
  c.width = 2;
  c.flags = AIGPU_QKV_BIAS;
  c.gradients = AIGPU_QKV_D_INPUT | AIGPU_QKV_D_BIAS;
  c.epsilon = 1.e-5f;
  constexpr float large = 0x1p48f;
  constexpr float amplified = 0x1p112f;
  float x[] = {large, -large, large, -large, 1};
  float zero[5]{};
  float dq[] = {amplified, -amplified};
  float dv = 2;
  float query[2], key[2], value, dx[5], db[5];
  p::Arrays arrays{};
  arrays.input = x;
  arrays.bias = zero;
  arrays.g_query = arrays.g_key = dq;
  arrays.g_value = &dv;
  arrays.query = query;
  arrays.key = key;
  arrays.value = &value;
  arrays.d_input = dx;
  arrays.d_bias = db;
  for (uint32_t mode : {AIGPU_QKV_RMS, AIGPU_QKV_LAYER}) {
    c.normalization = mode;
    REQUIRE(p::native::host(c, arrays, 7).success());
    REQUIRE(value == 1 && query[0] == 1 && key[1] == -1);
    double expected = double(amplified) * c.epsilon / std::pow(double(large), 3);
    for (size_t i = 0; i < 4; ++i) {
      NEAR(dx[i], i % 2 ? -expected : expected, 0, 1.e-6);
      REQUIRE(dx[i] == db[i]);
    }
    REQUIRE(dx[4] == 2 && db[4] == 2);
  }
  c.normalization = AIGPU_QKV_RMS;
  c.width = 3;
  float tied[] = {2, 2, 2, 2, 2, 2, 1};
  float gradients[] = {amplified, -amplified, 3};
  float q[3], k[3], out[7], bias[7]{}, bias_grad[7];
  arrays.input = tied;
  arrays.g_query = arrays.g_key = gradients;
  arrays.d_input = out;
  arrays.bias = bias;
  arrays.d_bias = bias_grad;
  arrays.query = q;
  arrays.key = k;
  REQUIRE(p::native::host(c, arrays, 9).success());
  double variance = 4. + c.epsilon;
  double expected = (3. - 4. / variance) / std::sqrt(variance);
  NEAR(out[2], expected, 1e-7, 1e-7);
  NEAR(bias_grad[5], expected, 1e-7, 1e-7);
  c.gradients = AIGPU_QKV_D_BIAS;
  arrays.d_input = nullptr;
  bias_grad[5] = 0;
  REQUIRE(p::native::host(c, arrays, 1).success());
  NEAR(bias_grad[5], expected, 1e-7, 1e-7);
}

} // namespace

int main() {
  geometry();
  planning();
  reverse_index();
  sensitivity();
  return check::done("QKV address permutations, head statistics and position reductions");
}
