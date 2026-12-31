// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/objectives/plan.hpp"
#include "aigpu_blas/ports/execution.hpp"
#include "tensor_fixture.hpp"

namespace {

using namespace tensor_fixture;
namespace ce = aigpu::dnn::objectives;
namespace ports = aigpu::blas::ports;

void layout_checks() {
  using ports::Array;
  using ports::Role;
  ports::Layout<5> layout;
  ports::Bindings<5> bound{};
  REQUIRE(layout.seal() == Status::wrong_order);
  REQUIRE(layout.check(bound.arrays) == Status::wrong_order);
  REQUIRE(layout.add(5, Role::input, 1, 3) == Status::invalid_argument);
  REQUIRE(layout.add(0, Role::absent, 1, 3) == Status::invalid_argument);
  REQUIRE(layout.add(0, Role::input, 0, 4) == Status::invalid_shape);
  REQUIRE(layout.add(0, Role::input, UINT32_MAX, UINT32_MAX) == Status::overflow);
  REQUIRE(layout.add(4, Role::temporary, 1, 5) == Status::ok);
  REQUIRE(layout.add(2, Role::output, 2, 3) == Status::ok);
  REQUIRE(layout.add(0, Role::input, 3, 2) == Status::ok);
  REQUIRE(layout.add(0, Role::input, 1, 4) == Status::wrong_order);
  REQUIRE(layout.add(3, Role::input, 3, 2) == Status::ok);
  REQUIRE(layout.seal() == Status::ok);
  REQUIRE(layout.seal() == Status::wrong_order);
  REQUIRE(layout.add(1, Role::input, 1, 1) == Status::wrong_order);
  REQUIRE(layout.index(1) == SIZE_MAX && layout.index(5) == SIZE_MAX);
  REQUIRE(layout.index(4) == 0 && layout.index(0) == 2);
  REQUIRE(layout.shapes().size == 4 && layout.elements(0) == 6);
  auto a = signal(6);
  std::vector<float> output(6, 9);
  bound.arrays[0] = bound.arrays[3] = Array::read(a.data());
  REQUIRE(layout.check(bound.arrays) == Status::invalid_argument);
  bound.arrays[2] = Array::write(a.data());
  REQUIRE(layout.check(bound.arrays) == Status::overlap);
  bound.arrays[2] = Array::write(output.data());
  Region inputs[]{location(a).region()};
  Region outputs[]{location(output).region()};
  REQUIRE(layout.check(bound.arrays, {outputs, 1}) == Status::overlap);
  REQUIRE(layout.check(bound.arrays, {}, {inputs, 1}) == Status::overlap);
  REQUIRE(layout.check(bound.arrays, {inputs, 1}, {inputs, 1}) == Status::overlap);
  REQUIRE(layout.check(bound.arrays, {inputs, 1}) == Status::ok);
  Region side[]{Region{42, 4}, Region{45, 4}};
  REQUIRE(layout.check(bound.arrays, {}, {side, 2}) == Status::overlap);
  auto compute = [&](const ports::Views<5>& views) -> ports::Outcome {
    REQUIRE(views.at(1).absent() && views.at(5).absent());
    REQUIRE(views.at(4).cols == 5 && views.at(0).rows == 3);
    REQUIRE(views.at(0).data.address == views.at(3).data.address);
    REQUIRE(views.at(2).data.address != location(output).address);
    views.at(2).data.as<float>()[3] = 3;
    return {Status::incomplete, ports::Stage::multiply};
  };
  REQUIRE(ports::host(layout, bound, compute).status == Status::incomplete);
  REQUIRE(output[3] == 9);
  a[5] = INFINITY;
  REQUIRE(ports::host(layout, bound, compute).status == Status::nonfinite);
  REQUIRE(output[3] == 9);
  ports::Engine inactive;
  REQUIRE(ports::run(inactive, layout.bytes() - 1, layout, bound, compute).status
          == Status::insufficient_storage);
}

void reduce_checks() {
  using ce::Reduction;
  using aigpu::dnn::LossRecord;
  std::vector<LossRecord> records{{1, 2, 4, 0, 2, 1, 0}, {0, 0, 0, 1}, {3, 4, 5, 2, 2, 0, 0}};
  std::vector<float> weights{3, 2};
  std::vector<ce::Statistics> reduced(1);
  auto& item = reduced.front();
  Span<const LossRecord> rows{records.data(), records.size()};
  auto label_mean = Reduction::label_mean;
  REQUIRE(ce::aggregate(rows, 2, label_mean, location(weights), item) == Status::ok);
  REQUIRE(item.denominator == 23 && item.objective == 10./23);
  REQUIRE(item.check(3, 2, label_mean) == Status::ok);
  REQUIRE(item.check(4, 2, label_mean) == Status::wrong_order);
  REQUIRE(item.check(3, 3, label_mean) == Status::wrong_order);
  REQUIRE(item.check(3, 2, Reduction::sum) == Status::wrong_order);
  item.summary.correct = 3;
  REQUIRE(item.check(3, 2, label_mean) == Status::malformed);
  item.summary.correct = 1;
  item.objective += 1;
  REQUIRE(item.check(3, 2, label_mean) == Status::malformed);
  weights[1] = -2;
  REQUIRE(ce::aggregate(rows, 2, label_mean, location(weights), item) == Status::invalid_argument);
  weights[1] = NAN;
  REQUIRE(ce::aggregate(rows, 2, label_mean, location(weights), item) == Status::nonfinite);
  REQUIRE(ce::aggregate(rows, 2, label_mean, {}, item) == Status::ok);
  REQUIRE(item.denominator == 9 && item.objective == 10./9);
  REQUIRE(ce::aggregate(rows, 2, static_cast<Reduction>(8), {}, item) == Status::unsupported);
  Pitched scalar({1, 1, Layout::row_major, {q::Format::f16}});
  ce::Finalize op{location(records), {}, location(reduced), scalar.output(), 3, 2, Reduction::mean};
  t::Metrics metrics;
  REQUIRE(t::run_host(op, 7, metrics) == Status::ok);
  scalar.expect({5});
  REQUIRE(item.denominator == 2 && item.summary.ignored == 1);
  op.reduction = Reduction::rows;
  REQUIRE(op.check() == Status::invalid_argument);
  op.scalar = {};
  REQUIRE(t::run_host(op, 3, metrics) == Status::ok);
  REQUIRE(item.denominator == 1 && item.objective == 10 && metrics.elements == 0);
  records[2].row = 1;
  REQUIRE(t::run_host(op, 2, metrics) == Status::wrong_order);
  op.statistics = op.evidence;
  REQUIRE(op.check() == Status::overlap);
}

void derivatives() {
  using ce::Reduction;
  constexpr size_t m = 4;
  constexpr size_t n = 35;
  std::vector<aigpu::dnn::LossRecord> rows(m);
  for (size_t i = 0; i < m; ++i) {
    rows[i] = {3, 1, 2, static_cast<uint32_t>(i), n, 1, 2};
  }
  std::vector<ce::Statistics> statistics(1);
  REQUIRE(ce::aggregate({rows.data(), m}, n, Reduction::rows, {}, statistics[0]) == Status::ok);
  Pitched upstream({m, 1, Layout::column_major, {q::Format::f16}});
  auto multiplier = upstream.fill({2, -4, 0, 8});
  ce::Adjoint source{upstream.tensor(), location(statistics), Reduction::rows};
  ce::Scale scale;
  double value = 17;
  REQUIRE(scale.value(0, value) == Status::invalid_argument);
  REQUIRE(ce::Scale::open(source, m, n, scale) == Status::ok);
  REQUIRE(scale.value(m, value) == Status::invalid_argument && value == 17);
  REQUIRE(scale.value(1, value) == Status::ok && value == -4);
  Pitched input({m, n, Layout::column_major, {q::Format::f16}});
  std::vector<uint32_t> labels{0, 10, 2, n - 1};
  std::vector<float> expected(m * n);
  input.fill(expected);
  aigpu::dnn::Logits logits;
  logits.input = input.tensor();
  aigpu::dnn::Targets sparse;
  sparse.classes = location(labels);
  aigpu::dnn::Classifier reader;
  aigpu::dnn::LossRecord record;
  REQUIRE(reader.row(0, record) == Status::invalid_argument);
  REQUIRE(reader.read(0, value) == Status::wrong_order);
  REQUIRE(aigpu::dnn::Classifier::open(logits, sparse, reader) == Status::ok);
  REQUIRE(reader.row(2, record) == Status::ok && record.label == 2 && record.prediction == 0);
  REQUIRE(reader.read(n, value) == Status::invalid_argument);
  REQUIRE(reader.read(1, value) == Status::ok && value == 1. / n);
  REQUIRE(reader.row(m, record) == Status::invalid_argument);
  REQUIRE(reader.read(1, value) == Status::wrong_order);
  ce::Samples evidence{logits, sparse, {}, {}, location(rows)};
  t::Metrics metrics;
  REQUIRE(t::run_host(evidence, 3, metrics) == Status::ok && !metrics.elements);
  for (size_t row = 0; row < m; ++row) {
    NEAR(rows[row].loss(), std::log(n), 1e-12, 0);
    for (size_t col = 0; col < n; ++col) {
      expected[row*n+col] = (1. / n - (col == labels[row])) * multiplier[row];
    }
  }
  for (auto format : formats) {
    Pitched output({m, n, Layout::row_major, format});
    ce::LogitGradient op{logits, sparse, source, output.output()};
    REQUIRE(t::run_host(op, 11, metrics) == Status::ok && metrics.elements == m * n);
    Encoded oracle(output.shape);
    oracle.fill(expected);
    output.expect(oracle.values());
    op.output = input.output();
    REQUIRE(op.check() == Status::invalid_layout);
    op.logits.input = output.tensor();
    op.output = output.output();
    REQUIRE(op.check() == Status::overlap);
  }

  auto values = input.fill(signal(m * n));
  Pitched mass({m, n, Layout::row_major, {q::Format::bf16}});
  Pitched target({m, n, Layout::row_major, {}});
  std::vector<float> targets(m * n, 0);
  for (size_t row = 0; row < m; ++row) {
    targets[row * n + row] = 3;
    targets[row * n + n - 1] = 1;
    double center = (3 * values[row * n + row] + values[row * n + n - 1]) / 4.;
    for (size_t col = 0; col < n; ++col) {
      auto index = row * n + col;
      expected[index] = multiplier[row] * (center - values[index]) * .75 / 4;
    }
  }
  mass.fill(targets);
  ce::MassGradient op;
  op.logits.input = input.tensor();
  op.targets.mass = mass.tensor();
  op.targets.smoothing = .25f;
  op.source = source;
  op.output = target.output();
  REQUIRE(t::run_host(op, 5, metrics) == Status::ok && metrics.elements == m * n);
  target.expect(expected, 1e-6, 1e-6);
  op.output = input.output();
  REQUIRE(op.check() == Status::invalid_layout);
  op.output = mass.output();
  REQUIRE(op.check() == Status::overlap);
  op.source.reduction = Reduction::label_mean;
  REQUIRE(op.check() == Status::invalid_argument);
  op.output = target.output();
  op.source = source;
  ++statistics[0].classes;
  REQUIRE(t::run_host(op, 1, metrics) == Status::wrong_order);
}

} // namespace

int main() {
  layout_checks();
  reduce_checks();
  derivatives();
  return check::done("classification layouts, evidence and padded pullbacks");
}
