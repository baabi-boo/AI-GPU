// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/score_runner.hpp"
#include "tensor_vx.hpp"

using namespace tensor_fixture;
using namespace aigpu::dnn;
namespace dev = aigpu::blas::device;

namespace {

constexpr size_t m = 2;
constexpr size_t n = 5;
constexpr Layout rows = Layout::row_major;
constexpr Layout cols = Layout::column_major;
constexpr q::Shape shape{m, n, rows, {q::Format::f32}};
constexpr q::Shape scalar{m, 1, rows, {q::Format::f32}};
const std::vector<float> data{-2, -1, 0, 1, 2, 0, 1, 1, -1, -1};

template <typename Operation>
void run(dev::Engine& engine, const Operation& operation, Status expected = Status::ok) {
  Metrics result;
  dev::Outcome outcome = engine.run(operation, &result);
  if (outcome.status != expected) {
    std::fprintf(stderr, "%s failed at worker %u: %s\n", invocation(operation).entry,
                 outcome.worker, describe(outcome.status));
  }
  REQUIRE(outcome.runtime == VX_SUCCESS && outcome.status == expected);
  if (outcome.success()) {
    REQUIRE(result.elements == operation.elements());
  }
}

void reductions(const fixture::Device& device, dev::Engine& engine, const DeviceTensor& x) {
  DeviceTensor output(device, scalar);
  fixture::Buffer<Summary> records(device, m);
  Reduce op{{x.tensor(), {}}, {output.output(), records.location(), Reduction::variance}};
  run(engine, op);
  output.expect({2, 0.8f});
  auto full = records.read();
  REQUIRE(full[0].argmax == 4 && full[1].argmin == 3);
  fixture::Buffer<Partial> scratch(device, m * 3);
  Partitions parts{scratch.location(), m, n, 3};
  run(engine, PartialRows{op.source, parts});
  op.output.reduction = Reduction::l1;
  run(engine, CombineRows{parts, op.output});
  output.expect({6, 4});
  auto observed = records.read();
  for (size_t row = 0; row < m; ++row) {
    NEAR(observed[row].moments.variance(), full[row].moments.variance(), 1e-12, 1e-12);
  }
  auto pieces = scratch.read();
  pieces[1].stop = n;
  scratch.write(pieces);
  run(engine, CombineRows{parts, op.output}, Status::wrong_order);
}

void normalization(const fixture::Device& device, dev::Engine& engine, const DeviceTensor& x) {
  DeviceTensor y(device, shape), dy(device, shape), dx(device, shape);
  fixture::Buffer<NormRecord> stats(device, m);
  Normalize op;
  op.output = y.output();
  op.norm.input = x.tensor();
  op.norm.epsilon = 0.25f;
  op.state = stats.location();
  run(engine, op);
  auto upstream = dy.fill(signal(m * n, 42));
  std::vector<float> expected(m * n), derivative(m * n), weight(n), bias(n);
  auto records = stats.read();
  for (size_t row = 0; row < m; ++row) {
    double inv = 1 / std::sqrt((row ? 0.8 : 2) + 0.25);
    NEAR(records[row].inverse, inv, 1e-12, 1e-12);
    double mean = 0;
    double product = 0;
    for (size_t col = 0; col < n; ++col) {
      size_t i = row * n + col;
      expected[i] = data[i] * inv;
      mean += upstream[i];
      product += data[i] * inv * upstream[i];
      weight[col] += data[i] * inv * upstream[i];
      bias[col] += upstream[i];
    }
    for (size_t col = 0; col < n; ++col) {
      size_t i = row * n + col;
      derivative[i] = inv * (upstream[i] - (mean + data[i] * inv * product) / n);
    }
  }
  y.expect(expected, 1e-6, 1e-6);
  NormDerivative source{op.norm, dy.tensor(), stats.location()};
  NormalizeBackward backward{source, {}, dx.output(), {}, {}, {}};
  run(engine, backward);
  dx.expect(derivative, 1e-6, 2e-6);
  run(engine, WarpNormalizeBackward{backward, VX_CFG_NUM_THREADS});
  dx.expect(derivative, 1e-6, 2e-6);
  DeviceTensor dw(device, {1, n, cols, {q::Format::f32}});
  DeviceTensor db(device, dw.host.shape);
  run(engine, NormParameters{source, dw.output(), db.output()});
  dw.expect(weight, 2e-6, 2e-6);
  db.expect(bias);
}

void classification(const fixture::Device& device, dev::Engine& engine, const DeviceTensor& x) {
  DeviceTensor y(device, shape), dy(device, shape), dx(device, shape);
  fixture::Buffer<Segment> windows(device, m);
  fixture::Buffer<SoftmaxRecord> state(device, m);
  windows.write({{0, 5}, {1, 3}});
  Softmax op;
  op.logits.input = x.tensor();
  op.logits.domain.segments = windows.location();
  op.output = y.output();
  op.state = state.location();
  run(engine, op);
  auto upstream = dy.fill(signal(m * n, 31));
  std::vector<float> probability(m * n), derivative(m * n);
  for (size_t row = 0; row < m; ++row) {
    double denominator = 0;
    double weighted = 0;
    for (size_t col = row; col < n - row; ++col) {
      size_t i = row * n + col;
      double p = std::exp(double(data[i]));
      denominator += p;
      weighted += p * upstream[i];
    }
    for (size_t col = row; col < n - row; ++col) {
      size_t i = row * n + col;
      double p = std::exp(double(data[i])) / denominator;
      probability[i] = p;
      derivative[i] = (upstream[i] - weighted / denominator) * p;
    }
  }
  y.expect(probability, 1e-7, 1e-6);
  SoftmaxBackward back{op.logits, dy.tensor(), dx.output(), {}, state.location()};
  run(engine, back);
  dx.expect(derivative, 1e-6, 2e-6);
  DeviceTensor losses(device, scalar);
  fixture::Buffer<uint32_t> classes(device, m);
  classes.write({4, 3});
  fixture::Buffer<LossRecord> evidence(device, m);
  CrossEntropy entropy;
  entropy.logits = op.logits;
  entropy.targets.classes = classes.location();
  entropy.losses = losses.output();
  entropy.d_input = dx.output();
  entropy.evidence = evidence.location();
  run(engine, entropy);
  losses.expect({-std::log(probability[4]), -std::log(probability[8])}, 1e-6, 1e-6);
  derivative = probability;
  derivative[4] -= 1;
  derivative[8] -= 1;
  dx.expect(derivative, 1e-6, 1e-6);
  fixture::Buffer<LossSummary> summary(device, 1);
  run(engine, ReduceLoss{evidence.location(), summary.location(), m, n});
  auto aggregate = summary.read()[0];
  NEAR(aggregate.accuracy(), 0.5, 0, 0);
  NEAR(aggregate.mean(), -std::log(probability[4] * probability[8]) / 2, 1e-6, 1e-6);
  run(engine, MeanGradient{dx.tensor(), dy.output(), summary.location()});
  for (float& value : derivative) {
    value *= 0.5f;
  }
  dy.expect(derivative, 1e-6, 1e-6);
  classes.write({4, 0});
  run(engine, entropy, Status::invalid_argument);
}

void cooperative(const fixture::Device& device, dev::Engine& engine) {
  constexpr size_t count = 35;
  DeviceTensor x(device, {1, count, rows, {q::Format::e3m2, q::Scaling::mx}});
  DeviceTensor y(device, {1, count, rows, {q::Format::f32}});
  auto values = x.fill(signal(count, 55));
  double sum = 0;
  double mass = 0;
  double square = 0;
  for (double v : values) {
    mass += std::exp(v);
    square += v * v;
    sum += v;
  }
  double mean = sum / count;
  double inverse = 1 / std::sqrt(square / count - mean * mean + 0.5);
  std::vector<float> probabilities, normalized;
  for (double v : values) {
    probabilities.push_back(std::exp(v) / mass);
    normalized.push_back((v - mean) * inverse);
  }
  Softmax soft;
  soft.logits.input = x.tensor();
  soft.output = y.output();
  run(engine, WarpSoftmax{soft, VX_CFG_NUM_THREADS});
  y.expect(probabilities, 1e-7, 2e-6);
  DeviceTensor dy(device, y.host.shape), dx(device, y.host.shape);
  auto gradients = dy.fill(signal(count, 10));
  double correction = 0;
  for (size_t i = 0; i < count; ++i) {
    correction += std::exp(double(values[i])) * gradients[i] / mass;
  }
  std::vector<float> expected(count);
  for (size_t i = 0; i < count; ++i) {
    expected[i] = std::exp(double(values[i])) * (gradients[i] - correction) / mass;
  }
  fixture::Buffer<SoftmaxRecord> tape(device, 1);
  soft.state = tape.location();
  ScoreLimits limits{engine.max_blocks(), VX_CFG_NUM_THREADS, 4096, Topology::split, 3};
  ScorePlan plan;
  REQUIRE(ScorePlan::choose(soft, limits, plan) == Status::ok);
  ScoreRunner runner;
  REQUIRE(ScoreRunner::create(engine, plan, runner).success());
  Metrics metrics;
  REQUIRE(runner.run(engine, soft, &metrics).success());
  REQUIRE(metrics.elements == count && tape.read()[0].sum.count == count);
  y.expect(probabilities, 1e-7, 2e-6);
  SoftmaxBackward back{soft.logits, dy.tensor(), dx.output(), {}, {}};
  REQUIRE(!runner.run(engine, back).success());
  REQUIRE(ScorePlan::choose(back, limits, plan) == Status::ok);
  REQUIRE(ScoreRunner::create(engine, plan, runner).success());
  REQUIRE(runner.run(engine, back, &metrics).success());
  REQUIRE(metrics.elements == count);
  dx.expect(expected, 1e-6, 1e-5);
  limits.topology = Topology::rows;
  back.state = soft.state;
  REQUIRE(ScorePlan::choose(back, limits, plan) == Status::ok);
  REQUIRE(ScoreRunner::create(engine, plan, runner).success());
  REQUIRE(runner.run(engine, back).success());
  dx.expect(expected, 1e-6, 1e-5);
  limits.topology = Topology::warp;
  REQUIRE(ScorePlan::choose(back, limits, plan) == Status::ok);
  REQUIRE(ScoreRunner::create(engine, plan, runner).success());
  REQUIRE(runner.run(engine, back, &metrics).success());
  REQUIRE(metrics.elements == count);
  dx.expect(expected, 1e-6, 1e-5);
  REQUIRE(ScorePlan::choose(soft, limits, plan) == Status::ok);
  REQUIRE(ScoreRunner::create(engine, plan, runner).success());
  soft.representation = Representation::logarithm;
  REQUIRE(runner.run(engine, soft).success());
  for (size_t i = 0; i < count; ++i) {
    expected[i] = values[i] - std::log(mass);
  }
  y.expect(expected, 1e-6, 1e-6);
  Normalize norm;
  norm.norm.input = x.tensor();
  norm.norm.epsilon = 0.5f;
  norm.output = y.output();
  run(engine, WarpNormalize{norm, VX_CFG_NUM_THREADS});
  y.expect(normalized, 1e-6, 2e-6);
  x.host.scales[1] = 255;
  x.upload();
  run(engine, WarpNormalize{norm, VX_CFG_NUM_THREADS}, Status::nonfinite);
  back.state = {};
  run(engine, WarpSoftmaxBackward{back, VX_CFG_NUM_THREADS}, Status::nonfinite);
}

void distant(const fixture::Device& device, dev::Engine& engine) {
  constexpr q::Shape geometry{2, 2, rows, {q::Format::f32}};
  DeviceTensor x(device, geometry), dy(device, geometry), y(device, geometry), dx(device, geometry);
  x.fill({0, -40, -40, 0});
  dy.fill({1e20f, 0, 0, 1e20f});
  fixture::Buffer<SoftmaxRecord> tape(device, 2);
  Softmax forward;
  forward.logits.input = x.tensor();
  forward.representation = Representation::logarithm;
  forward.output = y.output();
  forward.state = tape.location();
  run(engine, WarpSoftmax{forward, VX_CFG_NUM_THREADS});
  float log_peak = -std::log1p(std::exp(-40.));
  y.expect({log_peak, -40, -40, log_peak}, 0, 2e-6);
  SoftmaxBackward back{forward.logits, dy.tensor(), dx.output(), {}, forward.state,
                       Representation::logarithm};
  float value = 1e20f * std::exp(-40.);
  run(engine, back);
  dx.expect({value, -value, -value, value}, 0, 2e-6);
  back.representation = Representation::probability;
  back.state = {};
  run(engine, WarpSoftmaxBackward{back, VX_CFG_NUM_THREADS});
  dx.expect({value, -value, -value, value}, 0, 2e-6);
}

} // namespace

int main() {
  fixture::Device device;
  dev::Engine engine;
  REQUIRE(dev::Engine::create({device.device, device.queue, device.module}, 2, true, engine).success());
  DeviceTensor x(device, {m, n, cols, {q::Format::bf16}});
  REQUIRE(x.fill(data) == data);
  reductions(device, engine, x);
  normalization(device, engine, x);
  classification(device, engine, x);
  cooperative(device, engine);
  distant(device, engine);
  REQUIRE(engine.resolved() == 18);
  return check::done("RV64 DNN reductions");
}
