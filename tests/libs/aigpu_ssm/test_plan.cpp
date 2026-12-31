// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/ssm/backward.hpp"
#include "aigpu_dnn/ssm/launch.hpp"
#include "check.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <vector>

namespace {

using namespace aigpu::dnn::ssm;
using aigpu::kernels::Status;

Model model() {
  Model m;
  m.config = {2, 13, 12, 3, 6, 2, Model::valid ^ Model::required, Model::valid,
              AIGPU_SSM_FINAL | AIGPU_SSM_ENABLED | AIGPU_SSM_RESET | AIGPU_SSM_FINAL_UPSTREAM,
              0, 0, 0};
  return m;
}

void geometry() {
  Model m = model();
  Plan plan;
  REQUIRE(Plan::describe(m, plan) == Status::ok);
  REQUIRE(plan.workspace() == 8 * (72 * 13 + 72 + 2 * 2 * 2 * 3 + 2 * 2 * (18 + 12 + 6)));
  REQUIRE(plan.staging() == 4 * (2 * 13 * 12 * 3 + 2 * 72 + 2 * 13 * 6 + 18 + 2 * 2 * 13 * 2 * 3 + 12 + 6));
  REQUIRE(plan.capacity() == plan.workspace() + 2 * plan.staging() + 2 * 2 * 13);
  REQUIRE(Forward::tasks(m) == 4 && Backward::tasks(m) == 4 && Consolidate::tasks(m) == 36);
  auto bytes = plan.capacity();
  for (size_t i = 0; i < 6; ++i) {
    auto invalid = m;
    uint32_t* dimensions[] = {&invalid.config.batches, &invalid.config.tokens, &invalid.config.channels,
                              &invalid.config.states, &invalid.config.heads, &invalid.config.groups};
    *dimensions[i] = 0;
    REQUIRE(Plan::describe(invalid, plan) == Status::invalid_shape);
    REQUIRE(plan.capacity() == bytes && plan.ready());
    REQUIRE(plan.model().config.channels == 12);
  }
  Config& c = m.config;
  c.groups = 4;
  REQUIRE(m.check() == Status::invalid_shape);
  c.groups = 1;
  c.heads = 7;
  REQUIRE(m.check() == Status::invalid_shape);
  c.heads = 6;
  c.channels = 13;
  REQUIRE(m.check() == Status::invalid_shape);
  c.channels = 12;
  c.minimum = 1;
  c.maximum = 0.1f;
  REQUIRE(m.check() == Status::invalid_argument);
  c.maximum = std::numeric_limits<float>::infinity();
  REQUIRE(m.check() == Status::nonfinite);
  c.maximum = c.minimum;
  REQUIRE(m.check() == Status::ok);
  c.checkpoint = 1;
  REQUIRE(m.check() == Status::invalid_argument);
  c.checkpoint = c.tokens;
  REQUIRE(m.check() == Status::invalid_argument);
  c.checkpoint = 4;
  c.gradients = bit(AIGPU_SSM_X);
  REQUIRE(m.check() == Status::invalid_argument);
  c.checkpoint = 0;
  REQUIRE(m.check() == Status::ok);
  c.gradients = 0;
  REQUIRE(m.check() == Status::invalid_argument);
  c.controls &= ~AIGPU_SSM_FINAL_UPSTREAM;
  REQUIRE(m.check() == Status::ok);
  c.controls |= AIGPU_SSM_HEAD_SKIP;
  c.optional = 0;
  REQUIRE(m.check() == Status::invalid_argument);
  c.optional = bit(AIGPU_SSM_SKIP) | bit(AIGPU_SSM_DELTA);
  REQUIRE(m.check() == Status::invalid_argument);
  c.optional = bit(AIGPU_SSM_SKIP);
  c.gradients = bit(AIGPU_SSM_INITIAL);
  REQUIRE(m.check() == Status::invalid_argument);
  c.gradients = 0;
  c.batches = c.tokens = UINT32_MAX;
  REQUIRE(Plan::describe(m, plan) == Status::overflow);
  c.batches = 1;
  c.states = UINT32_MAX;
  c.groups = 3;
  REQUIRE(Plan::describe(m, plan) == Status::overflow);
  c.tokens = 1;
  c.channels = UINT32_MAX;
  c.heads = c.groups = 1;
  c.controls = AIGPU_SSM_FIXED_B | AIGPU_SSM_FIXED_C;
  c.gradients = bit(AIGPU_SSM_B) | bit(AIGPU_SSM_C);
  REQUIRE(Plan::describe(m, plan) == Status::overflow);
}

void tape() {
  Model m = model();
  for (size_t t = 3; t <= 32; ++t) {
    m.config.tokens = t;
    for (size_t w = 2; w < t; ++w) {
      m.config.checkpoint = w;
      REQUIRE(m.check() == Status::ok && m.tape_length() <= t);
      std::vector<size_t> timeline(m.tape_length(), SIZE_MAX);
      for (size_t i = 0; i < t; ++i) {
        size_t slot = m.slot(i);
        REQUIRE(slot < timeline.size());
        if (i) {
          REQUIRE(timeline[m.slot(i - 1)] == i - 1);
        }
        timeline[slot] = i;
      }
      for (size_t stop = t; stop;) {
        size_t begin = ((stop - 1) / w) * w;
        REQUIRE(timeline[m.slot(stop - 1)] == stop - 1);
        if (stop != t) {
          for (size_t j = begin; j + 1 < stop; ++j) {
            if (j) {
              REQUIRE(timeline[m.slot(j - 1)] == j - 1);
            }
            timeline[m.slot(j)] = j;
          }
        }
        for (size_t j = stop - 1; j > begin; --j) {
          REQUIRE(timeline[m.slot(j - 1)] == j - 1);
        }
        stop = begin;
      }
    }
  }
}

void ownership() {
  Model m = model();
  for (uint32_t mode = 0; mode < 16; ++mode) {
    m.config.controls = ((mode & 1) ? AIGPU_SSM_FIXED_B : 0)
                      | ((mode & 2) ? AIGPU_SSM_FIXED_C : 0)
                      | ((mode & 4) ? AIGPU_SSM_SCALAR_A : 0)
                      | ((mode & 8) ? AIGPU_SSM_HEAD_SKIP : 0);
    for (uint32_t mask = 0; mask <= Model::valid; ++mask) {
      m.config.gradients = mask;
      Plan plan;
      REQUIRE(Plan::describe(m, plan) == Status::ok);
      size_t outputs = Forward::elements(m) + Backward::elements(m) + Consolidate::elements(m);
      REQUIRE(plan.staging() == 4 * outputs);
      REQUIRE(plan.section(Carry).bytes == (m.reverse() ? 8 * 72 : 0));
      REQUIRE(plan.section(Tape).bytes == (m.saved() ? 8 * 72 * 13 : 8 * 72));
      for (bool reverse : {true, false}) {
        size_t parts = Cohort::partitions(m, reverse);
        bool dynamic = m.dynamic_gradient(reverse ? AIGPU_SSM_B : AIGPU_SSM_C);
        bool heads = reverse ? m.saved() : (m.wants(AIGPU_SSM_SKIP) && m.flag(AIGPU_SSM_HEAD_SKIP));
        REQUIRE(parts == (dynamic ? 2 : (heads ? 6 : 12)));
        size_t arrived = 0;
        for (size_t task = 0; task < parts * m.config.batches; ++task) {
          Cohort owner = Cohort::decode(m, reverse, task);
          REQUIRE(owner.sequence * 12 + owner.channels.begin == arrived);
          REQUIRE(owner.channels.end <= 12 && owner.group == owner.channels.begin / 6);
          if (dynamic || heads) {
            auto owned = owner.heads(m);
            REQUIRE(owned.begin * 2 == owner.channels.begin && owned.end * 2 == owner.channels.end);
          }
          arrived += owner.channels.end - owner.channels.begin;
        }
        REQUIRE(arrived == 24);
      }
    }
  }
}

void transitions() {
  Model m = model();
  Step step;
  REQUIRE(Step::decode(m, -1, step) == Status::invalid_argument);
  m.config.controls |= AIGPU_SSM_SOFTPLUS;
  REQUIRE(Step::decode(m, -100, step) == Status::ok);
  NEAR(step.slope, std::exp(-100.), 0, 1e-14);
  NEAR(step.duration, std::exp(-100.), 0, 1e-14);
  REQUIRE(Step::decode(m, 1000, step) == Status::ok && step.duration == 1000 && step.slope == 1);
  auto gate = Modulation::silu(-100);
  NEAR(gate.slope, -99 * std::exp(-100.), 0, 1e-14);
  NEAR(gate.value, -100 * std::exp(-100.), 0, 1e-14);
  m.config.minimum = .125f;
  m.config.maximum = 8;
  REQUIRE(Step::decode(m, -100, step) == Status::ok && step.duration == .125 && !step.slope);
  REQUIRE(Step::decode(m, 100, step) == Status::ok && step.duration == 8 && !step.slope);
  m.config.controls = 0;
  REQUIRE(Step::decode(m, .125, step) == Status::ok && step.slope == 1);
  REQUIRE(Step::decode(m, 8, step) == Status::ok && step.slope == 1);
  Transition op;
  REQUIRE(Transition::make(m, Step{.5, 1}, 1, op) == Status::invalid_argument);
  for (bool hold : {true, false}) {
    for (bool log : {true, false}) {
      m.config.controls = (hold ? AIGPU_SSM_EXACT_HOLD : 0) | (log ? AIGPU_SSM_LOG_A : 0);
      for (float raw : {-200.f, -7.f, -1.f, -.05f, -1e-7f, -1e-20f, 0.f}) {
        for (double dt : {0., 1e-20, 1e-8, .0001, .03, .5, 1., 3., 10.}) {
          REQUIRE(Transition::make(m, Step{dt, 1}, raw, op) == Status::ok);
          long double a = log ? -std::exp(static_cast<long double>(raw)) : raw;
          long double z = a * dt;
          long double decay = std::exp(z);
          long double scale = hold && a ? std::expm1(z) / a : dt;
          long double ds = 0;
          if (hold && z < -1e-2L) {
            ds = (dt * decay - scale) / a;
          } else if (hold) {
            long double term = static_cast<long double>(dt) * dt;
            for (size_t k = 0; k < 15; ++k) {
              ds += term / (k + 2);
              term *= z / (k + 1);
            }
          }
          long double slope = ds * (log ? a : 1);
          NEAR(op.scale, scale, 1e-280, 1e-13);
          NEAR(op.scale_slope(), slope, 1e-280, 2e-13);
          NEAR(op.apply(.25, -.75), .25L * decay - .75L * scale, 1e-15, 1e-12);
          NEAR(op.duration_slope(.25, -.75), .25L * a * decay - .75L * (hold ? decay : 1),
               1e-280, 2e-12);
          NEAR(op.parameter_slope(.25, -.75), .25L * dt * decay * (log ? a : 1) - .75L * slope,
               1e-280, 2e-12);
        }
      }
    }
  }
  m.config.controls = AIGPU_SSM_EXACT_HOLD | AIGPU_SSM_LOG_A;
  REQUIRE(Transition::make(m, Step{1, 1}, 1000, op) == Status::invalid_argument);
  REQUIRE(Transition::make(m, Step{1e-10, 1}, -740, op) == Status::ok);
  REQUIRE(op.scale == 1e-10);
  m.config.controls = AIGPU_SSM_EXACT_HOLD;
  REQUIRE(Transition::make(m, Step{.25, 1}, -3, op) == Status::ok);
  REQUIRE(op.duration_slope(0x1p100, 3 * 0x1p100) == 0);
}

} // namespace

int main() {
  geometry();
  tape();
  ownership();
  transitions();
  return check::done("SSM partitions, workspace, checkpoint mapping and transition derivatives");
}
