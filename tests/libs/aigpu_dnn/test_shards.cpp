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
    if (topology == Topology::warp) {
      REQUIRE(ScorePlan::choose(gradient, limits, plan) == Status::unsupported);
      return;
    }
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
    workspace[0].adjoint.low = 1;
    REQUIRE(t::run_host(merge, 2, metrics) == Status::malformed);
    workspace[0].adjoint.low = 0;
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

} // namespace

int main() {
  for (auto kind : {Representation::logarithm, Representation::probability}) {
    Batch sample(kind);
    for (auto mode : {Topology::automatic, Topology::rows, Topology::warp, Topology::split}) {
      sample.planned(mode);
    }
    sample.invalid();
  }
  return check::done("sharded score reduction");
}
