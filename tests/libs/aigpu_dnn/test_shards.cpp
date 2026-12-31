// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/score_plan.hpp"
#include "tensor_fixture.hpp"

using namespace tensor_fixture;
using namespace aigpu::dnn;

namespace {

constexpr Layout rows = Layout::row_major;
constexpr size_t m = 3;
constexpr size_t n = 1031;
constexpr size_t width = (n + 7) / 8;
constexpr q::Shape shape{m,n,rows,{q::Format::f32}};

struct Batch {
  Pitched x{{m,n,Layout::column_major,{q::Format::e2m1,q::Scaling::mx}}};
  Pitched y{shape};
  Pitched dy{shape};
  Pitched dx{shape};
  Pitched db{shape};
  std::vector<uint8_t> mask;
  std::vector<Segment> ranges{{0,0}, {2,866}, {0,n}};
  std::vector<float> offset = signal(n, 2);
  std::vector<float> scales{1,0.5f,1.25f};
  Logits logits;
  std::vector<float> probabilities;
  std::vector<float> logarithms;
  std::vector<float> gradients;
  std::vector<float> bias_gradients;
  std::vector<SoftmaxRecord> states;
  Representation kind;

  explicit Batch(Representation kind)
      : mask(width * m), probabilities(m * n), logarithms(m * n), gradients(m * n),
        bias_gradients(m * n), states(m), kind(kind) {
    auto inputs = x.fill(signal(m * n, 11));
    auto tangent = dy.fill(signal(m * n, 32));
    for (size_t row = 0; row < m; ++row) {
      for (size_t col = 0; col < n; ++col) {
        if ((col + 3 * row) % 7 > 1) {
          mask[row * width + col / 8] |= 1 << (col % 8);
        }
      }
    }
    logits = {x.tensor(), {}, location(offset), location(scales),
              {location(ranges), location(mask), width}, 0.375f, 0};
    for (size_t row = 0; row < m; ++row) {
      double mass = 0;
      double correction = 0;
      std::vector<double> weights(n);
      double scale = double(scales[row]) * logits.scale;
      for (size_t j = ranges[row].first; j < ranges[row].first + ranges[row].count; ++j) {
        if ((j + 3 * row) % 7 <= 1) {
          continue;
        }
        size_t i = row * n + j;
        weights[j] = std::exp(inputs[i] * scale + offset[j]);
        mass += weights[j];
        correction += tangent[i] * (kind == Representation::logarithm ? 1 : weights[j]);
      }
      if (!mass) {
        continue;
      }
      for (size_t col = 0; col < n; ++col) {
        if (!weights[col]) {
          continue;
        }
        size_t i = row * n + col;
        double p = weights[col] / mass;
        probabilities[i] = p;
        logarithms[i] = std::log(p);
        double dz = kind == Representation::probability
                  ? p * (tangent[i] - correction / mass) : tangent[i] - p * correction;
        gradients[i] = dz * scale;
        bias_gradients[i] = dz;
      }
    }
  }

  Softmax forward() {
    return {logits, y.output(), location(states), kind};
  }

  SoftmaxBackward backward() {
    return {logits, dy.tensor(), dx.output(), db.output(), {}, kind};
  }

  void planned(Topology topology) {
    auto op = forward();
    ScoreLimits limits{8,8,100000,topology,13,32};
    ScorePlan plan;
    REQUIRE(ScorePlan::choose(op, limits, plan) == Status::ok);
    bool split = topology == Topology::automatic || topology == Topology::split;
    REQUIRE(plan.topology() == (split ? Topology::split : topology));
    REQUIRE(plan.parts() == (split ? 13 : 0));
    std::vector<ScoreShard> workspace(plan.bytes() / sizeof(ScoreShard));
    REQUIRE(workspace.size() == (split ? m * 14 : 0));
    Metrics metrics;
    Buffer storage = location(workspace);
    REQUIRE(plan.run_host(op, storage, split ? 11 : 0, metrics) == Status::ok);
    REQUIRE(metrics.elements == m * n);
    y.expect(kind == Representation::probability ? probabilities : logarithms, 1e-7, 1e-6);
    REQUIRE(states[0].sum.count == 0 && states[1].sum.count > 0);
    auto gradient = backward();
    REQUIRE(plan.run_host(gradient, storage, split ? 11 : 0, metrics) == Status::wrong_order);
    REQUIRE(ScorePlan::choose(gradient, limits, plan) == Status::ok);
    REQUIRE(plan.run_host(gradient, storage, split ? 12 : 0, metrics) == Status::ok);
    REQUIRE(metrics.elements == 2 * m * n);
    dx.expect(gradients, 1e-6, 1e-5);
    db.expect(bias_gradients, 1e-6, 1e-5);
    gradient.state = op.state;
    if (split) {
      REQUIRE(plan.run_host(gradient, storage, 13, metrics) == Status::wrong_order);
    }
    limits.topology = Topology::automatic;
    REQUIRE(ScorePlan::choose(gradient, limits, plan) == Status::ok);
    REQUIRE(plan.topology() == Topology::rows);
    REQUIRE(plan.run_host(gradient, {}, 0, metrics) == Status::ok);
    dx.expect(gradients, 1e-6, 1e-5);
  }

  void invalid() {
    auto op = backward();
    ScoreLimits limits{4,8,0,Topology::split,8};
    ScorePlan plan;
    REQUIRE(ScorePlan::choose(op, limits, plan) == Status::insufficient_storage);
    limits.workspace = SIZE_MAX;
    REQUIRE(ScorePlan::choose(op, limits, plan) == Status::ok);
    std::vector<ScoreShard> workspace(plan.bytes() / sizeof(ScoreShard));
    Buffer storage = location(workspace);
    Metrics metrics;
    REQUIRE(plan.run_host(op, storage, 0, metrics) == Status::invalid_argument);
    REQUIRE(plan.run_host(op, op.d_input.data, 1, metrics) == Status::overlap);
    storage.bytes -= 1;
    REQUIRE(plan.run_host(op, storage, 1, metrics) == Status::insufficient_storage);
    storage.bytes += 1;
    ApplyScores apply;
    REQUIRE(plan.bind(op, storage, 7, apply) == Status::ok);
    SplitScores split{apply.problem};
    MergeScores merge{apply.problem, {}};
    REQUIRE(t::run_host(merge, 2, metrics) == Status::incomplete);
    REQUIRE(t::run_host(split, 5, metrics) == Status::ok);
    std::swap(workspace[1], workspace[0]);
    REQUIRE(t::run_host(merge, 2, metrics) == Status::wrong_order);
    std::swap(workspace[1], workspace[0]);
    workspace[0].adjoint.rest.low = 1;
    REQUIRE(t::run_host(merge, 2, metrics) == Status::malformed);
    workspace[0].adjoint.rest.low = 0;
    workspace[4].generation += 1;
    REQUIRE(t::run_host(merge, 2, metrics) == Status::wrong_order);
    workspace[4].generation -= 1;
    REQUIRE(t::run_host(merge, 2, metrics) == Status::ok);
    workspace.back().state.sum.maximum = INFINITY;
    REQUIRE(t::run_host(apply, 11, metrics) == Status::malformed);
    workspace.back().kind = static_cast<Representation>(3);
    REQUIRE(t::run_host(apply, 11, metrics) == Status::wrong_order);
    limits.blocks = UINT32_MAX;
    REQUIRE(ScorePlan::choose(op, limits, plan) == Status::overflow);
    limits.blocks = 1;
    limits.lanes = 31;
    REQUIRE(ScorePlan::choose(op, limits, plan) == Status::invalid_argument);
    size_t a, b;
    REQUIRE(ScoreStorage::capacity(UINT32_MAX, UINT32_MAX, UINT32_MAX, a, b) == Status::overflow);
  }
};

void sparse_tail(Representation kind) {
  constexpr size_t columns = 79;
  constexpr size_t height = 4;
  const q::Shape geometry{height, columns, rows, {q::Format::f32}};
  Pitched x(geometry), dy(geometry), dx(geometry);
  std::vector<float> raw(height * columns, -350.f);
  std::vector<float> upstream(raw.size());
  std::vector<float> expected(raw.size());
  std::vector<float> log_probability(raw.size(), -350.f);
  for (size_t row = 0; row < height; ++row) {
    size_t pivot = row * columns + row * 26;
    size_t rare = row * columns + ((pivot + 29) % columns);
    double tail = std::exp(-40.);
    raw[pivot] = 0;
    raw[rare] = -40;
    upstream[pivot] = 1.e20f;
    log_probability[pivot] = -std::log1p(tail);
    log_probability[rare] = -40.f;
    expected[pivot] = upstream[pivot] * tail / (1 + tail)
                    / (kind == Representation::probability ? 1 + tail : 1);
    expected[rare] = -expected[pivot];
  }
  x.fill(raw);
  dy.fill(upstream);
  SoftmaxBackward gradient;
  gradient.logits.input = x.tensor();
  gradient.upstream = dy.tensor();
  gradient.d_input = dx.output();
  gradient.representation = kind;
  for (uint32_t parts : {2u, 3u, 8u, 23u, 79u}) {
    ScoreLimits limits{64, 8, 1u << 18, Topology::split, parts};
    ScorePlan plan;
    REQUIRE(ScorePlan::choose(gradient, limits, plan) == Status::ok);
    REQUIRE(plan.parts() == parts);
    std::vector<ScoreShard> workspace(plan.bytes() / sizeof(ScoreShard));
    Metrics metrics;
    REQUIRE(plan.run_host(gradient, location(workspace), 7, metrics) == Status::ok);
    dx.expect(expected, 1e-30, 1e-6);
    for (size_t row = 0; row < height; ++row) {
      auto& record = workspace[height * parts + row];
      REQUIRE(record.state.sum.argmax == row * 26);
      NEAR(record.state.sum.tail, std::exp(-40.), 0, 1e-13);
    }
    ApplyScores apply;
    REQUIRE(plan.bind(gradient, location(workspace), 7, apply) == Status::ok);
    auto& last = workspace.back();
    last.adjoint.anchor = NAN;
    REQUIRE(t::run_host(apply, 3, metrics) == Status::malformed);
    last.adjoint.anchor = 1.e20f;
    last.state.sum.tail = 1;
    REQUIRE(t::run_host(apply, 3, metrics) == Status::malformed);
    if (kind == Representation::logarithm) {
      Softmax forward{gradient.logits, dx.output(), {}, kind};
      REQUIRE(ScorePlan::choose(forward, limits, plan) == Status::ok);
      REQUIRE(plan.run_host(forward, location(workspace), 8, metrics) == Status::ok);
      dx.expect(log_probability, 0, 1e-6);
    }
  }
}

void cancelling_adjoint(Representation kind) {
  const q::Shape geometry{1, 3, rows, {q::Format::f32}};
  Pitched x(geometry), dy(geometry), dx(geometry), y(geometry);
  x.fill({0, 0, 0});
  dy.fill({0x1p100f, -0x1p100f, 3});
  std::vector<SoftmaxRecord> tape(1);
  Softmax forward;
  forward.logits.input = x.tensor();
  forward.output = y.output();
  forward.state = location(tape);
  forward.representation = kind;
  Metrics metrics;
  REQUIRE(t::run_host(forward, 1, metrics) == Status::ok);
  double expected = kind == Representation::probability ? 2. / 3. : 2.;
  for (auto topology : {Topology::rows, Topology::warp, Topology::split}) {
    ScoreLimits limits{2, 4, 4096, topology, 3};
    for (bool saved : {false, true}) {
      if (saved && topology == Topology::split) {
        continue;
      }
      SoftmaxBackward back{forward.logits, dy.tensor(), dx.output(), {}, {}, kind};
      if (saved) {
        back.state = forward.state;
      }
      ScorePlan plan;
      REQUIRE(ScorePlan::choose(back, limits, plan) == Status::ok);
      std::vector<ScoreShard> workspace(plan.bytes() / sizeof(ScoreShard));
      REQUIRE(plan.run_host(back, location(workspace), plan.bytes() ? 11 : 0, metrics) == Status::ok);
      NEAR(dx.packed().values()[2], expected, 0, 1e-6);
    }
  }
}

void precedence() {
  ScoreGradient first;
  ScoreGradient later;
  REQUIRE(first.include(6, 2, 8) == Status::ok);
  REQUIRE(first.include(8, 1, -2) == Status::ok);
  REQUIRE(later.include(1, 2, 7) == Status::ok);
  REQUIRE(first.merge(later) == Status::ok);
  REQUIRE(first.sum.count == 3 && first.sum.argmax == 1);
  REQUIRE(first.adjoint.anchor == 7);
  NEAR(first.adjoint.rest.value(), 1 - 9 * std::exp(-1.), 1e-13, 1e-13);
  later.kind = Representation::logarithm;
  REQUIRE(first.merge(later) == Status::wrong_order);
  later.fixed = true;
  REQUIRE(later.include(3, 1, 2) == Status::wrong_order);
  first = later;
  first.adjoint.anchor = -1;
  REQUIRE(first.merge(later) == Status::wrong_order);
  ExponentialSum empty;
  empty.tail = 1;
  REQUIRE(empty.check() == Status::malformed);
}

} // namespace

int main() {
  for (auto kind : {Representation::logarithm, Representation::probability}) {
    cancelling_adjoint(kind);
    sparse_tail(kind);
    Batch sample(kind);
    for (auto mode : {Topology::automatic, Topology::rows, Topology::warp, Topology::split}) {
      sample.planned(mode);
    }
    sample.invalid();
  }
  precedence();
  return check::done("sharded score reduction");
}
