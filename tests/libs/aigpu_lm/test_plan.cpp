// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/lm/binding.hpp"
#include "aigpu_dnn/lm/launch.hpp"
#include "aigpu_dnn/lm/runner.hpp"
#include "tensor_fixture.hpp"

#include <cstring>
#include <limits>

namespace {

using namespace tensor_fixture;
namespace lm = aigpu::dnn::lm;
using aigpu::dnn::LossRecord;
using aigpu::dnn::Score;

lm::Config example() {
  lm::Config c{};
  c.rows = 2;
  c.classes = 5;
  c.width = 3;
  c.chunk = 2;
  c.reduction = AIGPU_CE_MEAN;
  c.ignore = UINT32_MAX;
  c.scale = .25f;
  return c;
}

void memory() {
  auto c = example();
  c.flags = 511;
  lm::Storage storage;
  lm::Plan plan;
  REQUIRE(lm::Storage::bind(plan, {}, storage) == Status::wrong_order);
  REQUIRE(lm::Plan::build(c, plan) == Status::ok);
  const auto sizes = plan.sizes();
  Buffer region{65536, sizes.device_bytes};
  REQUIRE(lm::Storage::bind(plan, region, storage) == Status::ok);
  size_t offset = 0;
  for (size_t i = 0; i < lm::Slots; ++i) {
    auto part = plan.section(i);
    REQUIRE(part.offset == offset);
    REQUIRE(part.bytes == storage.planes[i].bytes);
    REQUIRE(part.bytes && storage.planes[i].address == region.address + offset);
    REQUIRE(part.offset % lm::alignment(i) == 0);
    offset += part.bytes;
  }
  REQUIRE(offset == sizes.device_bytes);
  REQUIRE(storage.check() == Status::ok);
  REQUIRE(storage.overlaps({region.address, 1}));
  REQUIRE(!storage.overlaps({region.address + offset, 1}));
  REQUIRE(lm::Block{storage, 3}.check() == Status::invalid_argument);
  REQUIRE(lm::Block{storage, 1, 1}.check() == Status::invalid_argument);
  storage.planes[lm::DInput].address = storage.planes[lm::Evidence].address;
  REQUIRE(storage.check() == Status::overlap);
  REQUIRE(lm::Storage::bind(plan, region, storage) == Status::ok);
  storage.planes[lm::Input].bytes++;
  REQUIRE(storage.check() == Status::invalid_shape);
  --region.bytes;
  REQUIRE(lm::Storage::bind(plan, region, storage) == Status::insufficient_storage);
  ++region.bytes;
  ++region.address;
  REQUIRE(lm::Storage::bind(plan, region, storage) == Status::misaligned);
  lm::native::Engine engine;
  auto outcome = lm::native::run(engine, offset - 1, c, {});
  REQUIRE(outcome.status == Status::insufficient_storage && outcome.stage == lm::Stage::allocate);

  auto invalid = [&](auto mutate) {
    auto copy = c;
    mutate(copy);
    REQUIRE(lm::Plan::build(copy, plan) != Status::ok);
    auto saved = plan.sizes();
    REQUIRE(!std::memcmp(&saved, &sizes, sizeof(saved)));
  };
  invalid([](auto& x) { x.reduction = 5; });
  invalid([](auto& x) { x.flags = AIGPU_LM_D_BIAS; });
  invalid([](auto& x) { x.flags = 512; });
  invalid([](auto& x) { x.reserved = 1; });
  invalid([](auto& x) { x.rows = 0; });
  invalid([](auto& x) { x.width = 0; });
  invalid([](auto& x) { x.classes = 0; });
  invalid([](auto& x) { x.chunk = 6; });
  invalid([](auto& x) { x.cap = -1; });
  invalid([](auto& x) { x.scale = 0; });
  invalid([](auto& x) { x.z_loss = -1; });
  invalid([](auto& x) { x.smoothing = 1.01f; });
  invalid([](auto& x) { x.smoothing = NAN; });
  invalid([](auto& x) { x.cap = INFINITY; });
  invalid([](auto& x) { x.classes = x.rows = x.width = UINT32_MAX; });
  invalid([](auto& x) { x.rows = x.classes = x.chunk = UINT32_MAX; });
  if (sizeof(size_t) == 8) {
    c = example();
    c.classes = c.rows = UINT32_MAX;
    c.chunk = 0;
    REQUIRE(lm::Plan::build(c, plan) == Status::ok);
    REQUIRE(!plan.sizes().logits);
    c.flags = AIGPU_LM_LOGITS;
    REQUIRE(lm::Plan::build(c, plan) == Status::overflow);
  }
}

void segments() {
  auto c = example();
  for (uint32_t n : {1U, 3U, 32U, 513U, 13003U, UINT32_MAX}) {
    for (uint32_t chunk : {0U, 1U, 3U, 8U, 15U, 257U, n}) {
      if (chunk > n) {
        continue;
      }
      c.chunk = chunk;
      c.classes = n;
      lm::Shape shape{c};
      size_t previous = 0;
      lm::Slice slice;
      for (size_t i = 0; i < shape.segments(); ++i) {
        REQUIRE(shape.segment(i, slice) == Status::ok);
        REQUIRE(slice.first == previous && slice.end > previous);
        REQUIRE(slice.first % shape.chunk() == 0);
        REQUIRE(slice.end == n || slice.end % shape.chunk() == 0);
        previous = slice.end;
      }
      REQUIRE(previous == n);
      REQUIRE(shape.segment(shape.segments(), slice) != Status::ok);
      REQUIRE(shape.block(shape.blocks(), slice) == Status::invalid_argument);
      REQUIRE(shape.block(shape.blocks() - 1, slice) == Status::ok && slice.end == n);
      REQUIRE(slice.count() <= shape.chunk());
    }
  }
}

void partials() {
  auto c = example();
  c.smoothing = .2f;
  c.z_loss = .0625f;
  lm::Shape shape{c};
  const double values[] = {-5, -7, 2, -3, 2};
  double mass = 0;
  double gap = 0;
  for (size_t j = 0; j < c.classes; ++j) {
    mass += std::exp(values[j] - 2);
    gap += (2 - values[j]) * (j == 4 ? .84 : .04);
  }
  const double log_mass = std::log(mass);
  const double z = 2 + log_mass;
  aigpu::dnn::TargetRow target;
  target.primary = 4;
  target.weight = 3;
  for (size_t mask = 0; mask < 16; ++mask) {
    lm::Partial combined;
    lm::Partial part;
    for (size_t j = 0; j < c.classes; ++j) {
      REQUIRE(part.push(j, {values[j], .5}, j == 4 ? .84 : .04, j == 4) == Status::ok);
      if (j == 4 || (mask & (1U << j))) {
        REQUIRE(combined.append(part, 4) == Status::ok);
        part = {};
        part.first = j + 1;
      }
    }
    REQUIRE(combined.winner == 2);
    NEAR(combined.gaps.value(), gap, 1e-15, 0);
    lm::Row row;
    LossRecord loss;
    REQUIRE(lm::Row::finalize(shape, 0, target, combined, row, loss) == Status::ok);
    NEAR(row.hard_nll, log_mass, 1e-14, 0);
    NEAR(row.partition(), z, 1e-14, 0);
    NEAR(loss.entropy, 3 * (gap + log_mass), 1e-14, 0);
    NEAR(loss.regularization, 3 * z * z / 16, 1e-14, 0);
    for (size_t j = 0; j < c.classes; ++j) {
      double weight = j == 4 ? .84 : .04;
      double expected = (1 + z / 8) * std::exp(values[j] - 2) / mass - weight;
      NEAR(row.derivative(j, values[j], weight), expected, 1e-14, 0);
    }
    REQUIRE(combined.append(part, 4) == Status::wrong_order);
    REQUIRE(combined.check(1, {0, 5}, 4) == Status::wrong_order);
    combined.tail.high = -1;
    REQUIRE(combined.check(0, {0, 5}, 4) == Status::malformed);
  }
}

void tape() {
  auto c = example();
  c.flags = AIGPU_LM_D_INPUT | AIGPU_LM_D_WEIGHT;
  lm::Shape shape{c};
  lm::Storage data{shape};
  std::vector<lm::Partial> shards(shape.partials());
  std::vector<lm::Row> rows(c.rows);
  std::vector<LossRecord> records(c.rows);
  std::vector<lm::Statistics> stats(1);
  std::vector<lm::Summary> report(1);
  std::vector<lm::Delta> delta(shape.derivatives());
  std::vector<lm::Accumulator> sums(shape.accumulators());
  std::vector<uint32_t> ids{2, 0};
  auto x = signal(shape.input(), 1);
  auto w = signal(shape.weights(), 3);
  std::vector<float> dx(x.size()), dw(w.size()), y(1), dy(1, 2);
  data.planes[lm::Shards] = location(shards);
  data.planes[lm::Distributions] = location(rows);
  data.planes[lm::Evidence] = location(records);
  data.planes[lm::Batch] = location(stats);
  data.planes[lm::Report] = location(report);
  data.planes[lm::Derivatives] = location(delta);
  data.planes[lm::Accumulators] = location(sums);
  data.planes[lm::Input] = location(x);
  data.planes[lm::Weight] = location(w);
  data.planes[lm::Labels] = location(ids);
  data.planes[lm::Loss] = location(y);
  data.planes[lm::Upstream] = location(dy);
  data.planes[lm::DInput] = location(dx);
  data.planes[lm::DWeight] = location(dw);
  REQUIRE(data.check() == Status::ok);
  lm::Projection projection;
  Score score;
  REQUIRE(projection.value(0, 0, score) == Status::wrong_order);
  REQUIRE(lm::Projection::open(data, projection) == Status::ok);
  REQUIRE(projection.value(0, 5, score) == Status::invalid_argument);
  auto run = [&](auto operation) {
    aigpu::tensor::Metrics metrics;
    return aigpu::tensor::run_host(operation, 7, metrics);
  };
  REQUIRE(run(lm::Project{data}) == Status::ok);
  std::swap(shards[0], shards[1]);
  REQUIRE(run(lm::Classify{data}) == Status::wrong_order);
  std::swap(shards[0], shards[1]);
  REQUIRE(run(lm::Classify{data}) == Status::ok);
  std::swap(rows[0], rows[1]);
  REQUIRE(run(lm::Summarize{data}) == Status::wrong_order);
  std::swap(rows[0], rows[1]);
  REQUIRE(run(lm::Summarize{data}) == Status::ok);
  lm::Block block{data};
  std::swap(ids[0], ids[1]);
  REQUIRE(run(lm::Differentiate{block}) == Status::wrong_order);
  std::swap(ids[0], ids[1]);
  for (; block.index < shape.blocks(); ++block.index) {
    if (block.index) {
      REQUIRE(run(lm::Parameters{block}) == Status::wrong_order);
    }
    REQUIRE(run(lm::Differentiate{block}) == Status::ok);
    std::swap(delta[0], delta[1]);
    REQUIRE(run(lm::Parameters{block}) == Status::wrong_order);
    std::swap(delta[0], delta[1]);
    REQUIRE(run(lm::Parameters{block}) == Status::ok);
    if (block.index) {
      ++sums[0].next;
      REQUIRE(run(lm::Activation{block}) == Status::wrong_order);
      --sums[0].next;
    }
    REQUIRE(run(lm::Activation{block}) == Status::ok);
  }
  lm::Arrays arrays{};
  arrays.input = x.data();
  arrays.weight = w.data();
  arrays.upstream = dy.data();
  arrays.labels = ids.data();
  arrays.loss = y.data();
  arrays.d_input = dx.data();
  arrays.d_weight = dw.data();
  arrays.summary = report.data();
  auto input_grad = dx;
  auto weight_grad = dw;
  REQUIRE(lm::native::host(c, arrays, 1).success());
  REQUIRE(dx == input_grad && dw == weight_grad);
}

void binding() {
  auto c = example();
  c.rows = 5;
  c.flags = AIGPU_LM_PREDICTION;
  lm::Plan plan;
  lm::Binding bound;
  REQUIRE(bound.validate() == Status::wrong_order);
  REQUIRE(lm::Plan::build(c, plan) == Status::ok);
  auto x = signal(15, 4);
  std::vector<uint32_t> labels(5), predicted(5, 99), ids(5);
  std::vector<float> staging(1);
  lm::Summary target{};
  lm::Summary report{};
  report.loss.active = report.loss.denominator = 5;
  float y = 9;
  lm::Arrays a{};
  a.input = a.weight = x.data();
  a.labels = labels.data();
  a.loss = &y;
  a.prediction = predicted.data();
  a.summary = &target;
  REQUIRE(lm::Binding::connect(plan, a, bound) == Status::ok);
  REQUIRE(bound.validate() == Status::ok);
  REQUIRE(bound.publish(report, location(predicted), location(staging)) == Status::overlap);
  ids.back() = 5;
  REQUIRE(bound.publish(report, location(ids), location(staging)) == Status::malformed);
  ids.back() = 4;
  staging[0] = 1;
  REQUIRE(bound.publish(report, location(ids), location(staging)) == Status::malformed);
  staging[0] = NAN;
  REQUIRE(bound.publish(report, location(ids), location(staging)) == Status::nonfinite);
  staging[0] = 0;
  report.hard_nll = -1;
  REQUIRE(bound.publish(report, location(ids), location(staging)) == Status::malformed);
  report.hard_nll = 1;
  REQUIRE(predicted.back() == 99 && y == 9 && !target.loss.active);
  REQUIRE(bound.publish(report, location(ids), location(staging)) == Status::ok);
  REQUIRE(predicted.back() == 4 && y == 0 && target.loss.active == 5);
}

} // namespace

int main() {
  memory();
  segments();
  partials();
  tape();
  binding();
  return check::done("LM head segmented projection, gradient tape and publication");
}
