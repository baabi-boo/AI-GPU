// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/pcen/runner.hpp"
#include "check.hpp"

#include <algorithm>
#include <cmath>
#include <random>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::pcen;
using aigpu::kernels::Status;

void selection() {
  std::mt19937 gen(891);
  for (size_t channels = 1; channels < 70; ++channels) {
    std::vector<float> source(channels);
    std::vector<double> queue(channels);
    for (auto& x : source) {
      x = gen() % 5;
    }
    for (uint32_t radius = 0; radius <= channels; ++radius) {
      detail::Selection sliding(source.data(), channels, radius, queue.data());
      for (size_t c = 0; c < channels; ++c) {
        auto first = source.begin() + (c < radius ? 0 : c-radius);
        auto stop = source.begin() + std::min(channels, c+radius+1);
        size_t index = std::max_element(first, stop)-source.begin();
        REQUIRE(sliding.next() == index);
      }
    }
    for (auto& x : source) {
      x = 0;
    }
    detail::Selection full(source.data(), channels, UINT32_MAX, queue.data());
    for (size_t c = 0; c < channels; ++c) {
      REQUIRE(full.next() == 0);
    }
  }
}

void precision() {
  auto state = detail::transition({1, 0}, 0, 0x1p-80);
  REQUIRE(state.high == 1 && state.low == -0x1p-80);
  state = detail::transition(state, 1, .75);
  REQUIRE(detail::add(state, -1).value() == -0x1p-82);
  detail::Parameters p{.5, 1, 1, .5, 0x1p-90};
  detail::Response r;
  REQUIRE(r.evaluate(2, {1, 0}, p) == Status::ok);
  NEAR(r.self(2, {}, .5, p), 0x1p-91/std::sqrt(3.), 0, 1e-14);
  NEAR(r.strength, -0x1p-90/std::sqrt(3.), 0, 1e-14);
  REQUIRE(r.evaluate(-1, {1, 0}, p) == Status::invalid_argument);
  REQUIRE(r.evaluate(0, {-1, 0}, p) == Status::invalid_argument);
  detail::Pullback reverse;
  REQUIRE(reverse.evaluate(p, 1, 1, {1, -0x1p-80}, 0, {0x1p80, 0}, true, false)
          == Status::ok);
  REQUIRE(reverse.smoothing.value() == 1);
}

struct Recorder {
  std::vector<std::string> names;
  size_t writes = 0;

  template <class Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    REQUIRE(pass.tasks() > 0);
    names.push_back(invocation(pass).entry);
    writes += pass.elements();
    return {};
  }
};

void schedules() {
  Model m;
  auto& s = m.config;
  s = {5, 117, 4, 1, 0, 0, 0, 0};
  for (s.flags = 0; s.flags < 128; ++s.flags) {
    for (s.gradients = 0; s.gradients < 256; ++s.gradients) {
      s.shared = s.gradients & 248;
      s.stride = s.gradients ? 11 : 0;
      bool invalid = ((s.flags & 16) && (s.flags & 2))
                  || ((s.flags & 64) && !s.gradients)
                  || ((s.gradients & 2) && !(s.flags & 1))
                  || ((s.gradients & 4) && !(s.flags & 2));
      Sizes sizes;
      REQUIRE(Bridge::requirements(s, sizes).success() != invalid);
      if (!invalid) {
        REQUIRE(sizes.checkpoint_rows == (s.gradients ? 11 : 0));
        REQUIRE(sizes.workspace_bytes == sizes.checkpoint_bytes + sizes.replay_bytes
                                      + sizes.recurrence_bytes + sizes.partial_bytes);
        REQUIRE(sizes.signal_elements == 5*117*4 && sizes.state_elements == 20);
        REQUIRE(sizes.parameter_elements == 20-3*m.parameters());
        Recorder recorder;
        REQUIRE(Interface::evaluate(recorder, Data{m}).success());
        REQUIRE(recorder.names.front() == "aigpu_pcen_forward");
        REQUIRE(recorder.names.size() == 1u + bool(s.gradients) + bool(s.gradients & 248));
        if (s.gradients) {
          REQUIRE(recorder.names[1] == "aigpu_pcen_reverse");
        }
        if (s.gradients & 248) {
          REQUIRE(recorder.names[2] == "aigpu_pcen_reduce");
        }
        REQUIRE(recorder.writes*4 == sizes.staging_bytes);
      }
    }
  }
}

void storage() {
  Config s{3, 900, 64, 3, 3, 8, 255, 30};
  Sizes tiled, full;
  REQUIRE(Bridge::requirements(s, tiled).success());
  REQUIRE(tiled.checkpoint_bytes == 3*30*64*16);
  REQUIRE(tiled.replay_bytes == tiled.checkpoint_bytes);
  REQUIRE(tiled.partial_bytes == 3*5*64*16);
  REQUIRE(tiled.parameter_elements == 257);
  s.stride = 1;
  REQUIRE(Bridge::requirements(s, full).success());
  REQUIRE(!full.replay_bytes);
  REQUIRE(full.workspace_bytes > 10*tiled.workspace_bytes);
  REQUIRE(full.staging_bytes == tiled.staging_bytes);
  REQUIRE(full.checkpoint_bytes == 30*tiled.checkpoint_bytes);
  Model model;
  model.config = s;
  Plan layout;
  REQUIRE(Plan::describe(model, layout) == Status::ok);
  std::vector<double> arena((layout.capacity()+7)/8);
  Data d{};
  REQUIRE(Data::device(layout, {reinterpret_cast<uintptr_t>(arena.data()), arena.size()*8}, d)
          == Status::ok);
  REQUIRE(detail::Record(d, 3).open() == Status::invalid_argument);
  detail::Record item(d, 2);
  REQUIRE(item.signal(899, 63) == tiled.signal_elements-1);
  REQUIRE(item.state(63) == tiled.state_elements-1);
  bool restart;
  REQUIRE(item.restart(900, restart) == Status::invalid_argument);
  detail::Parameters p;
  REQUIRE(detail::Parameters::read(d, 64, p) == Status::invalid_argument);
  for (auto field : {&Config::batches, &Config::frames, &Config::channels, &Config::stride}) {
    Config bad = s;
    bad.*field = 0;
    REQUIRE(!Bridge::requirements(bad, full).success());
  }
  for (auto field : {&Config::flags, &Config::shared, &Config::gradients, &Config::stride}) {
    Config bad = s;
    bad.*field = UINT32_MAX;
    REQUIRE(!Bridge::requirements(bad, full).success());
  }
  s.channels = s.frames = UINT32_MAX;
  REQUIRE(!Bridge::requirements(s, full).success());
  REQUIRE(full.staging_bytes == tiled.staging_bytes);
}

} // namespace

int main() {
  selection();
  precision();
  schedules();
  storage();
  return check::done("PCEN window selection, sensitivities, storage and launch contracts");
}
