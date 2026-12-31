// SPDX-License-Identifier: Apache-2.0

#include "aigpu_flash/paged/projection.hpp"
#include "tensor_fixture.hpp"

using namespace tensor_fixture;
using namespace aigpu::flash;
namespace p = aigpu::flash::paged;

static void prefix_errors() {
  Geometry grid{5, 2, 4, 4, 2, 3, 2};
  std::vector<Sequence> limits{{0, 4}, {1, 0}, {}, {2, 2}, {0, 2}};
  Batch batch{grid, location(limits)};
  p::PrefixPlan plan;
  REQUIRE(p::PrefixPlan::capture(batch, p::Times::queries, plan) == Status::ok);
  REQUIRE(plan.bytes() == 5 * 16 + 6 * 4);
  auto prefix = plan.prefix();
  REQUIRE(prefix.total == 3);
  size_t slot;
  size_t time;
  REQUIRE(prefix.locate(0, slot, time) == Status::ok && slot == 1 && time == 0);
  REQUIRE(prefix.locate(1, slot, time) == Status::ok && slot == 3 && time == 0);
  REQUIRE(prefix.locate(2, slot, time) == Status::ok && slot == 3 && time == 1);
  REQUIRE(prefix.locate(3, slot, time) == Status::invalid_argument);
  std::vector<uint32_t> offsets{0, 0, 1, 1, 3, 3};
  prefix.starts = location(offsets);
  REQUIRE(prefix.validate() == Status::ok);
  for (size_t i = 0; i < offsets.size(); ++i) {
    ++offsets[i];
    REQUIRE(prefix.validate() == Status::malformed);
    --offsets[i];
  }
  prefix.starts.bytes -= 1;
  REQUIRE(prefix.check() == Status::insufficient_storage);
  prefix.starts = prefix.batch.limits;
  REQUIRE(prefix.check() == Status::overlap);
  REQUIRE(p::PrefixPlan::capture(batch, p::Times::keys, plan) == Status::ok);
  REQUIRE(plan.prefix().total == 8);
  limits[0].keys = 5;
  REQUIRE(p::PrefixPlan::capture(batch, p::Times::keys, plan) == Status::invalid_shape);
  REQUIRE(plan.prefix().validate() == Status::ok);
  limits.assign(5, {});
  batch.limits = location(limits);
  REQUIRE(p::PrefixPlan::capture(batch, p::Times::keys, plan) == Status::ok);
  q::Shape shape;
  REQUIRE(plan.shape(p::Feature::query, p::Form::matrix, {}, shape) == Status::invalid_shape);
  REQUIRE(plan.shape(static_cast<p::Feature>(99), p::Form::matrix, {}, shape) == Status::unsupported);
}

static void rearrange(Order layout, p::Times times, p::Feature feature) {
  Geometry grid{5, 3, 4, 6, 2, 11, 33, layout};
  std::vector<Sequence> sequences{{2, 0}, {0, 1}, {1, 2}, {3, 0}, {0, 4}};
  p::PrefixPlan plan;
  REQUIRE(p::PrefixPlan::capture({grid, location(sequences)}, times, plan) == Status::ok);
  size_t heads = feature == p::Feature::query || feature == p::Feature::output ? 6 : 2;
  size_t width = feature == p::Feature::query || feature == p::Feature::key ? 11 : 33;
  size_t tokens = times == p::Times::queries ? 6 : 7;
  size_t capacity = times == p::Times::queries ? 3 : 4;
  std::vector<float> values = signal(tokens * heads * width, 69);
  std::vector<float> padded(sequences.size() * capacity * heads * width, 0);
  size_t position = 0;
  for (size_t b = 0; b < sequences.size(); ++b) {
    size_t count = times == p::Times::queries ? sequences[b].queries : sequences[b].keys;
    for (size_t i = 0; i < count; ++i) {
      for (size_t h = 0; h < heads; ++h) {
        size_t row = b * capacity * heads;
        row += layout == Order::token_major ? i * heads + h : h * capacity + i;
        std::copy_n(values.begin() + position, width, padded.begin() + row * width);
        position += width;
      }
    }
  }
  REQUIRE(position == values.size());
  constexpr p::Form forms[] = {p::Form::compact, p::Form::matrix, p::Form::padded};
  for (auto source : forms) {
    q::Shape shape;
    REQUIRE(plan.shape(feature, source, {q::Format::f16}, shape) == Status::ok);
    shape.layout = Layout::column_major;
    Pitched input(shape);
    input.fill(source == p::Form::padded ? padded : values);
    for (auto destination : forms) {
      REQUIRE(plan.shape(feature, destination, {}, shape) == Status::ok);
      Pitched output(shape);
      p::Repack operation{plan.prefix(), input.tensor(), output.output(), 0, feature,
                          source, destination};
      t::Metrics metrics;
      REQUIRE(t::run_host(operation, 13, metrics) == Status::ok);
      REQUIRE(metrics.elements == shape.rows * shape.cols);
      output.expect(destination == p::Form::padded ? padded : values);
      operation.first = 1;
      REQUIRE(operation.check() != Status::ok);
    }
  }
}

static void fused() {
  p::Config config{{3, 2, 5, 4, 2, 5, 3}, {8, 2, 2}};
  p::Snapshot empty;
  REQUIRE(p::Snapshot::empty(config, empty) == Status::ok);
  p::Change changes[3];
  REQUIRE(p::Change::fresh(2, 2, 5, changes[0]) == Status::ok);
  REQUIRE(p::Change::fresh(1, 1, 0, changes[2]) == Status::ok);
  p::PrefixPlan plan;
  REQUIRE(p::PrefixPlan::self_attention(empty, {changes, 3}, plan) == Status::ok);
  REQUIRE(plan.prefix().total == 3);
  Pitched matrix({3, 36, Layout::row_major, formats[13]});
  auto decoded = matrix.fill(signal(108, 2));
  std::vector<float> queries(120, 0);
  std::vector<float> keys(30);
  std::vector<float> values(18);
  for (size_t i = 0; i < 3; ++i) {
    auto first = decoded.begin() + i * 36;
    std::copy_n(first, 20, queries.begin() + (i == 2 ? 80 : i * 20));
    std::copy_n(first + 20, 10, keys.begin() + i * 10);
    std::copy_n(first + 30, 6, values.begin() + i * 6);
  }
  Pitched q_data({24, 5, Layout::row_major, {}});
  Pitched k_data({6, 5, Layout::row_major, {}});
  Pitched v_data({6, 3, Layout::row_major, {}});
  p::Projection split{plan.prefix(), matrix.tensor(), q_data.output(),
                      {k_data.output(), v_data.output()}};
  Host host{7};
  auto report = split.run(host);
  REQUIRE(report.success() && report.launches == 3 && report.metrics.elements == 168);
  q_data.expect(queries);
  k_data.expect(keys);
  v_data.expect(values);
  split.incoming.values.data = split.incoming.keys.data;
  REQUIRE(split.run(host).status == Status::overlap);
  changes[0].queries = 1;
  REQUIRE(p::PrefixPlan::self_attention(empty, {changes, 3}, plan) == Status::invalid_argument);
  REQUIRE(p::PrefixPlan::appended(empty, {changes, 3}, plan) == Status::ok);
  REQUIRE(plan.prefix().total == 3 && plan.prefix().times == p::Times::keys);
  Pitched cross({3, 16, Layout::column_major, {}});
  decoded = cross.fill(signal(48, 9));
  for (size_t i = 0; i < 3; ++i) {
    auto first = decoded.begin() + i * 16;
    std::copy_n(first, 10, keys.begin() + i * 10);
    std::copy_n(first + 10, 6, values.begin() + i * 6);
  }
  split = {plan.prefix(), cross.tensor(), {}, {k_data.output(), v_data.output()}};
  report = split.run(host);
  REQUIRE(report.success() && report.launches == 2);
  k_data.expect(keys);
  v_data.expect(values);
}

int main() {
  prefix_errors();
  fused();
  for (auto order : {Order::head_major, Order::token_major}) {
    for (auto times : {p::Times::queries, p::Times::keys}) {
      for (auto feature : {p::Feature::query, p::Feature::key, p::Feature::value, p::Feature::output}) {
        rearrange(order, times, feature);
      }
    }
  }
  return check::done("ragged projection packing");
}
