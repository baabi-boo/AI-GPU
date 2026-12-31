// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/delta/runner.hpp"
#include "check.hpp"

#include <limits>
#include <set>

namespace {

using namespace aigpu::dnn::delta;
using aigpu::kernels::Status;
constexpr uint32_t all = Model::valid;
constexpr uint32_t controls = (1U << 11) - 1;

Model training() {
  Model m;
  m.config = {2, 7, 4, 2, 3, 5, all ^ Model::required, all, controls, 3, .25f, .125f};
  return m;
}

void schedule() {
  for (uint32_t tokens = 3; tokens <= 65; ++tokens) {
    Model m = training();
    m.config.tokens = tokens;
    for (uint32_t checkpoint = 2; checkpoint < tokens; ++checkpoint) {
      m.config.checkpoint = checkpoint;
      Plan plan;
      REQUIRE(Plan::describe(m, plan) == Status::ok);
      std::set<size_t> saved;
      size_t end = 0;
      for (size_t w = 0; w < m.windows(); ++w) {
        auto interval = m.window(w);
        REQUIRE(interval.begin == end);
        REQUIRE(interval.end > interval.begin && interval.end - interval.begin <= checkpoint);
        end = interval.end;
        REQUIRE(saved.insert(m.slot(end - 1)).second);
      }
      REQUIRE(end == tokens);
      for (size_t w = 0; w < m.windows(); ++w) {
        auto interval = m.window(w);
        std::set<size_t> live;
        for (size_t t = interval.begin; t < interval.end; ++t) {
          REQUIRE(m.slot(t) < m.length());
          REQUIRE(live.insert(m.slot(t)).second);
          REQUIRE(bool(saved.count(m.slot(t))) == (t == interval.end - 1));
        }
      }
      REQUIRE(m.length() <= tokens);
      REQUIRE(m.count(Tape) == m.states() * m.length());
    }
  }
}

void storage() {
  Model m = training();
  auto& c = m.config;
  REQUIRE(m.states() == 120 && m.samples() == 56 && m.vectors() == 28);
  REQUIRE(m.count(Tape) == 600 && m.count(Carry) == 240);
  REQUIRE(m.count(DecayAdjoint) == 48 && m.count(RatePartial) == 16);
  REQUIRE(m.count(QueryAdjoint) == 24 && m.count(KeyAdjoint) == 24);
  for (uint32_t mask = 0; mask <= all; ++mask) {
    c.gradients = mask;
    c.controls = mask ? controls : (controls ^ AIGPU_DELTA_FINAL_UPSTREAM);
    c.checkpoint = m.saved() ? 3 : 0;
    Sizes sizes{};
    REQUIRE(Bridge::requirements(c, sizes).success());
    REQUIRE(sizes.result_elements == 280 && sizes.final_elements == 120);
    size_t result = 400;
    size_t inputs = mask ? 400 : 0;
    size_t work = 0;
    for (size_t i = 0; i < Model::operands; ++i) {
      REQUIRE(sizes.elements[i] == m.operand_count(i));
      result += (mask & (1U << i)) ? sizes.elements[i] : 0;
      inputs += sizes.elements[i];
    }
    for (size_t slot = 0; slot < ScratchCount; ++slot) {
      work += m.count(slot);
    }
    REQUIRE(sizes.workspace_bytes == work * 8);
    REQUIRE(sizes.staging_bytes == result * 4);
    REQUIRE(sizes.device_bytes == work * 8 + (inputs + result) * 4 + 28);
    size_t outputs = detail::Forward::elements(m);
    if (m.reverse()) {
      outputs += detail::Backward::elements(m);
    }
    if (m.parameters()) {
      outputs += detail::Parameters::elements(m);
    }
    REQUIRE(outputs == result);
    REQUIRE(detail::Signals::tasks(m) == m.samples());
    REQUIRE(detail::Forward::tasks(m) == 40);
    REQUIRE(detail::Backward::tasks(m) == (mask & 3 ? 4 : 8));
  }
}

void topology() {
  for (uint32_t g = 1; g <= 7; ++g) {
    for (uint32_t n = 1; n <= 5; ++n) {
      for (uint32_t grad : {1U, 2U, 4U, all}) {
        Model m = training();
        auto& c = m.config;
        c.heads = n * g;
        c.groups = g;
        c.gradients = grad;
        c.checkpoint = 0;
        REQUIRE(m.check() == Status::ok);
        std::set<size_t> touched;
        auto tasks = detail::Backward::tasks(m);
        for (size_t task = 0; task < tasks; ++task) {
          auto owner = detail::Owner::at(m, task);
          REQUIRE(owner.batch < c.batches && owner.group < c.groups);
          for (size_t h = owner.heads.begin; h < owner.heads.end; ++h) {
            REQUIRE(h < c.heads && h / n == owner.group);
            REQUIRE(touched.insert(owner.batch * c.heads + h).second);
          }
        }
        REQUIRE(touched.size() == m.heads());
      }
    }
  }
}

void invalid() {
  Model m = training();
  auto& c = m.config;
  Plan plan;
  REQUIRE(Plan::describe(m, plan) == Status::ok);
  c.groups = 3;
  REQUIRE(Plan::describe(m, plan) == Status::invalid_shape);
  REQUIRE(plan.model().config.groups == 2);
  c.groups = 1;
  c.tokens = 0;
  REQUIRE(m.check() == Status::invalid_shape);
  c.tokens = 3;
  REQUIRE(m.check() == Status::invalid_argument);
  c.checkpoint = 1;
  REQUIRE(m.check() == Status::invalid_argument);
  c.checkpoint = 0;
  c.scale = -1;
  REQUIRE(m.check() == Status::invalid_argument);
  c.scale = std::numeric_limits<float>::infinity();
  REQUIRE(m.check() == Status::nonfinite);
  c.scale = 1;
  c.optional |= 1;
  REQUIRE(m.check() == Status::invalid_argument);
  c.optional ^= 1;
  c.controls ^= AIGPU_DELTA_SOFTPLUS;
  REQUIRE(m.check() == Status::invalid_argument);
  c.controls = controls | (1U << 20);
  REQUIRE(m.check() == Status::unsupported);
  c.controls = AIGPU_DELTA_FINAL_UPSTREAM;
  c.gradients = c.optional = 0;
  c.epsilon = 0;
  REQUIRE(m.check() == Status::invalid_argument);
  c.controls = 0;
  REQUIRE(m.check() == Status::ok);
  REQUIRE(!m.prepared() && !m.reverse());
  c.heads = c.keys = c.values = UINT32_MAX;
  REQUIRE(m.check() == Status::overflow);
  c.keys = c.values = 1;
  c.batches = c.tokens = UINT32_MAX;
  REQUIRE(m.check() == Status::overflow);
}

void tails() {
  detail::Retain coefficient;
  REQUIRE(detail::Retain::direct(.125, coefficient) == Status::invalid_argument);
  REQUIRE(detail::Retain::direct(-1000, coefficient) == Status::ok);
  REQUIRE(coefficient.value == 0 && coefficient.step == 1);
  for (double rate : {50., 700., 1000., 1e30}) {
    REQUIRE(detail::Retain::derive(-rate, .125, rate, coefficient) == Status::ok);
    double amount = std::exp(.125);
    NEAR(coefficient.value, std::exp(-amount), 0, 1e-14);
    NEAR(coefficient.step, -amount, 0, 1e-14);
    NEAR(coefficient.rate, -amount, 0, 1e-14);
  }
  REQUIRE(detail::Retain::derive(2, 0, 1000, coefficient) == Status::ok);
  REQUIRE(!coefficient.value && !coefficient.step && !coefficient.rate);
}

} // namespace

int main() {
  schedule();
  storage();
  topology();
  invalid();
  tails();
  return check::done("Gated delta storage, reverse owners, checkpoint slots and decay tails");
}
