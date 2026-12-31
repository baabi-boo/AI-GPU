// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/ctc/runner.hpp"
#include "check.hpp"

#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::ctc;
using aigpu::kernels::Status;

Model sample() {
  Model model;
  model.config = {2, 255, 9, 60, 0, AIGPU_CTC_LOGITS, AIGPU_CTC_ROWS,
                  AIGPU_CTC_POSTERIOR | AIGPU_CTC_D_SCORES, 16, 0, 1, 0};
  return model;
}

void state_machine() {
  const uint32_t transcript[] = {1, 1, 3, 2};
  const uint32_t first[] = {0, 3, 4, 5};
  const uint32_t stop[] = {2, 5, 6, 8};
  Target target{transcript, first, stop, 0, 4, 8};
  REQUIRE(target.check(4) == Status::ok && target.check(3) == Status::malformed);
  REQUIRE(target.states() == 9 && target.finals() == 7);
  REQUIRE(target.minimum_frames() == 5);
  REQUIRE(!target.skip(1) && !target.skip(3) && target.skip(5) && target.skip(7));
  for (size_t time = 0; time < target.frames; ++time) {
    for (size_t s = 0; s < target.states(); ++s) {
      auto next = Choices::after(target, s, time);
      REQUIRE(next.count <= 3);
      for (size_t c = 0; c < 4; ++c) {
        bool possible = false;
        for (size_t j = s; j <= s + 2 && j < target.states(); ++j) {
          if (target.label(j) == c && target.allowed(j, time) && (j - s < 2 || target.skip(j))) {
            REQUIRE(!possible);
            possible = true;
          }
        }
        REQUIRE(next.contains(c) == possible);
      }
    }
  }
  Target empty{};
  REQUIRE(empty.states() == 1 && !empty.finals());
  REQUIRE(Choices::after(empty, 0, 0).contains(0));
}

void probabilities() {
  float values[] = {-80, -120, -160, 0, -40};
  Emission row{values, nullptr, 5, AIGPU_CTC_LOGITS, 1, 0};
  Distribution d;
  REQUIRE(d.evaluate(row) == Status::ok);
  REQUIRE(d.normalizer.column == 3);
  NEAR(d.normalizer.log_mass, std::exp(-40.), 0, 1e-15);
  NEAR(d.excluded(row, {{3}, 1}), std::exp(-40.), 0, 1e-15);
  NEAR(d.excluded(row, {{3, 4}, 2}), std::exp(-80.), 0, 1e-15);
  NEAR(d.excluded(row, {{3, 4, 0}, 3}), std::exp(-120.), 0, 1e-15);
  REQUIRE(d.excluded(row, {{1, 4, 2}, 3}) == 1);
  REQUIRE(d.excluded(row, {{1, 4, 3}, 3}) == std::exp(-80.));
  double record[4];
  d.normalizer.store(record);
  Normalizer restored;
  REQUIRE(Normalizer::load(record, 5, restored) == Status::ok && restored.column == 3);
  for (double value : {-1., 5., .5, std::numeric_limits<double>::infinity()}) {
    record[3] = value;
    REQUIRE(Normalizer::load(record, 5, restored) == Status::malformed);
    REQUIRE(restored.column == 3);
  }
  row.cap = 1;
  NEAR(row.slope(4), 4*std::exp(-80.), 0, 1e-15);
  auto tail = row.centered(row.affine(4), row.affine(0));
  NEAR(tail.value(), 2*std::exp(-80.), 0, 1e-15);
  values[3] = 1;
  row.kind = AIGPU_CTC_LOG_PROBS;
  REQUIRE(row.check() == Status::invalid_argument);
  values[3] = -std::numeric_limits<float>::infinity();
  REQUIRE(row.check() == Status::nonfinite);
}

void semiring() {
  Path zero;
  Path one = Path::unit();
  Path tiny = one.extend({-1100, .125});
  REQUIRE(!zero.reachable() && zero.mass() == 0);
  REQUIRE(one.reachable() && one.mass() == 1);
  REQUIRE(tiny.reachable() && tiny.mass() == 0 && tiny.greater(zero));
  REQUIRE(!one.combine(zero).reachable() && !zero.combine(tiny).reachable());
  REQUIRE(tiny.combine(one).log.value() == -1099.875);
  Path shifted = Path{{-1e35, -45}};
  shifted.join({{-1e35, -46}});
  auto offset = difference(shifted.log, {-1e35, 0});
  NEAR(offset.value(), -45 + std::log1p(std::exp(-1.)), 1e-15, 0);
  detail::Occupancy occ;
  REQUIRE(detail::Occupancy::evaluate(AIGPU_CTC_LOGITS, {-40, 0}, {{-1e-25, 0}}, one,
                                      occ) == Status::ok);
  NEAR(occ.gradient, 1e-25*std::exp(-40.), 0, 1e-15);
  REQUIRE(detail::Occupancy::evaluate(AIGPU_CTC_LOGITS, {-1e20, 0}, one, {{-1e20, 0}},
                                      occ) == Status::ok);
  REQUIRE(occ.posterior == 1 && occ.gradient == -1);
  REQUIRE(detail::Occupancy::evaluate(AIGPU_CTC_LOGITS, {}, zero, zero,
                                      occ) == Status::malformed);
}

struct Recorder {
  std::vector<std::string> names;
  size_t elements = 0;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& op) {
    REQUIRE(op.tasks());
    names.emplace_back(invocation(op).entry);
    elements += op.elements();
    return {};
  }
};

void schedules() {
  Model m = sample();
  Sizes sizes;
  REQUIRE(Bridge::requirements(m.config, sizes).success());
  REQUIRE(sizes.checkpoint_rows == 16);
  REQUIRE(m.count(Checkpoints) == 2*16*121*2);
  REQUIRE(m.count(Alpha) == 2*15*121*2);
  m.config.stride = 1;
  Sizes full;
  REQUIRE(Bridge::requirements(m.config, full).success());
  REQUIRE(full.workspace_bytes > sizes.workspace_bytes*4);
  REQUIRE(full.staging_bytes == sizes.staging_bytes);
  REQUIRE(full.reverse_bytes == sizes.reverse_bytes);
  for (unsigned kind = 0; kind < 3; ++kind) {
    for (unsigned reduction = 0; reduction < 4; ++reduction) {
      for (unsigned flags = 0; flags < 256; ++flags) {
        auto& c = m.config;
        c.kind = kind;
        c.reduction = reduction;
        c.flags = flags;
        c.stride = m.reverse() ? 3 : 0;
        bool invalid = (kind && m.has(AIGPU_CTC_BIAS))
                    || (m.has(AIGPU_CTC_D_BIAS) && !m.has(AIGPU_CTC_BIAS))
                    || (m.has(AIGPU_CTC_D_WEIGHTS) && !m.has(AIGPU_CTC_WEIGHTS));
        REQUIRE(Bridge::requirements(c, sizes).success() == !invalid);
        if (invalid) {
          continue;
        }
        REQUIRE(sizes.loss_elements == (reduction == 0 ? 2 : 1));
        REQUIRE(sizes.upstream_elements == (m.gradients() ? sizes.loss_elements : 0));
        REQUIRE(sizes.workspace_bytes == sizes.score_record_bytes
                + sizes.forward_bytes + sizes.reverse_bytes);
        REQUIRE((sizes.checkpoint_rows == 85) == m.reverse());
        REQUIRE(m.count(Stop) == (m.has(AIGPU_CTC_WINDOWS) ? 120 : 0));
        Recorder recorder;
        REQUIRE(Interface::evaluate(recorder, Data{m}).success());
        REQUIRE(recorder.names.front() == "aigpu_ctc_forward");
        REQUIRE(recorder.names.back() == "aigpu_ctc_reduce");
        REQUIRE(recorder.names.size() == 2u + m.reverse());
        REQUIRE(recorder.elements * 4 == sizes.staging_bytes);
      }
    }
  }
}

void guards() {
  auto reject = [](auto change) {
    Model m = sample();
    change(m.config);
    Plan plan;
    REQUIRE(Plan::describe(m, plan) != Status::ok);
    REQUIRE(!plan.ready());
  };
  reject([](Config& c) { c.batches = 0; });
  reject([](Config& c) { c.classes = 0; });
  reject([](Config& c) { c.tokens = 0; });
  reject([](Config& c) { c.kind = 3; });
  reject([](Config& c) { c.blank = c.classes; });
  reject([](Config& c) { c.flags = 256; });
  reject([](Config& c) { c.reduction = 4; });
  reject([](Config& c) { c.reserved = 2; });
  reject([](Config& c) { c.scale = 0; });
  reject([](Config& c) { c.cap = -1; });
  reject([](Config& c) { c.cap = std::numeric_limits<float>::quiet_NaN(); });
  reject([](Config& c) { c.stride = 0; });
  reject([](Config& c) { c.flags = 0; });
  reject([](Config& c) { c.stride = c.tokens + 1; });
  reject([](Config& c) { c.kind = AIGPU_CTC_PROJECTED; c.scale = .25f; });
  reject([](Config& c) { c.kind = AIGPU_CTC_LOG_PROBS; c.cap = 2; });
  reject([](Config& c) { c.batches = c.classes = UINT32_MAX; });
  reject([](Config& c) { c.stride = c.tokens = c.targets = UINT32_MAX; });
  reject([](Config& c) { c.batches = c.tokens = UINT32_MAX; });
  reject([](Config& c) { c.targets = c.batches = UINT32_MAX; });
}

} // namespace

int main() {
  state_machine();
  probabilities();
  semiring();
  schedules();
  guards();
  return check::done("CTC path arithmetic, blank topology, checkpoint schedules and shape bounds");
}
