// SPDX-License-Identifier: Apache-2.0

#include "reference.hpp"

using namespace moe_test;

static void sweep() {
  m::HostStorage storage;
  for (uint32_t n = 1; n <= 108; ++n) {
    uint32_t width = 2 + n % 9;
    uint32_t groups = 1 + n % 5;
    uint32_t selected = 1 + (n / 3) % groups;
    uint32_t top = 1 + (n * 13) % (width * selected);
    Spec spec{1 + n % 31, width * groups, top, groups, selected, n % 7,
              1 + n % 8, 0.25f + (n % 6)};
    spec.scoring = n % 3 ? Scoring::sigmoid : Scoring::softmax;
    spec.grouping = n % 3 == 2 ? Grouping::corrected_pair : Grouping::maximum;
    spec.priority = static_cast<Priority>((n / 3) % 3);
    spec.normalize = static_cast<Normalize>((n / 9) % 3);
    spec.epoch = n;
    Problem sample(spec, n);
    if (n % 2) {
      sample.enabled.resize(spec.tokens);
      for (size_t i = 0; i < spec.tokens; ++i) {
        sample.enabled[i] = i % 5 != 4;
      }
    }
    auto workspace = sample.solve(storage, 1 + n % 19);
    sample.reference().compare(workspace.tape.map);
  }
  Problem stress({9, 512, 31, 16, 4, 0, 16});
  stress.reference().compare(stress.solve(storage).tape.map);
}

static void ties() {
  m::HostStorage storage;
  for (auto priority : {Priority::token, Priority::probability, Priority::choice}) {
    auto sample = example();
    sample.spec.priority = priority;
    std::fill(sample.logits.begin(), sample.logits.end(), -3.f);
    std::fill(sample.correction.begin(), sample.correction.end(), -2.f);
    auto reference = sample.reference();
    reference.compare(sample.solve(storage, 1, false).tape.map);
    reference.compare(sample.solve(storage, 41).tape.map);
    REQUIRE(reference.choices[0] == 0 && reference.choices[1] == 1 && reference.choices[2] == 2);
    REQUIRE(reference.accepted == 6);
    sample.enabled.assign(sample.spec.tokens, 0);
    sample.logits[0] = NAN;
    sample.reference().compare(sample.solve(storage).tape.map);
  }
}

static void extremes() {
  Problem shifted({2, 4, 2});
  shifted.logits = {1e30f, -1e30f, 1e30f, .5f, -1e30f, -1e30f, -1e30f, -1e30f};
  m::HostStorage storage;
  shifted.reference().compare(shifted.solve(storage).tape.map);
  auto corrected = example();
  corrected.correction = {-1, -1, 1, 1, 2, -2, -2, -2};
  corrected.logits.assign(corrected.spec.scores(), 0);
  corrected.reference().compare(corrected.solve(storage).tape.map);
  auto workspace = storage.workspace();
  corrected.logits.assign(corrected.spec.scores(), -1000.f);
  m::Host runner;
  m::Routing operation{corrected.inputs(), workspace};
  auto report = operation.run(runner);
  REQUIRE(report.status == Status::rejected && report.phase == m::Phase::gate);
  corrected.logits[0] = INFINITY;
  report = operation.run(runner);
  REQUIRE(report.status == Status::nonfinite && report.launches == 1);
  corrected.enabled[0] = 2;
  REQUIRE(operation.run(runner).status == Status::malformed);
}

static void formats_test() {
  auto sample = example();
  m::HostStorage storage;
  auto workspace = sample.solve(storage);
  m::Host runner{7};
  for (auto spec : formats) {
    Pitched logits({sample.spec.tokens, sample.spec.experts, columns, spec});
    Pitched corrections({1, sample.spec.experts, rows, spec});
    auto rounded = sample;
    rounded.logits = logits.fill(sample.logits);
    rounded.correction = corrections.fill(sample.correction);
    m::Inputs inputs{logits.tensor(), corrections.tensor(), location(rounded.enabled)};
    auto report = m::Routing{inputs, workspace}.run(runner, true);
    REQUIRE(report.success());
    rounded.reference().compare(workspace.tape.map);
  }
}

int main() {
  sweep();
  ties();
  extremes();
  formats_test();
  return check::done("grouped expert ranking, admission and packed rows");
}
