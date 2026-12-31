// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/channel_norm/runner.hpp"
#include "check.hpp"

#include <array>
#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::channel_norm;
using aigpu::kernels::Status;

Model sample() {
  Model m;
  m.config = {2, {2, 3}, 3, 6, 62, 15, AIGPU_CHANNEL_ENABLED | AIGPU_CHANNEL_SAVE,
              AIGPU_CHANNEL_BATCH, 0, 2, 5, 1e-5f, .1f};
  return m;
}

void geometry() {
  for (uint32_t mode = 0; mode < 4; ++mode) {
    for (uint32_t groups : {1U, 2U, 3U, 6U}) {
      if (mode != AIGPU_CHANNEL_GROUP && groups != 1) {
        continue;
      }
      for (uint32_t layout = 0; layout < 2; ++layout) {
        auto m = sample();
        auto& c = m.config;
        c.controls |= layout;
        c.mode = mode;
        if (mode == AIGPU_CHANNEL_GROUP) {
          c.optional = 14;
          c.groups = groups;
          c.momentum = 0;
        } else if (mode == AIGPU_CHANNEL_FROZEN) {
          c.partitions = 0;
          c.momentum = 0;
        }
        REQUIRE(m.check() == Status::ok);
        auto g = m.geometry();
        bool batch = mode == AIGPU_CHANNEL_BATCH || mode == AIGPU_CHANNEL_FROZEN;
        size_t n = mode == AIGPU_CHANNEL_GROUP ? 3 * groups : (batch ? 6 : 18);
        REQUIRE(g.records == n && g.extent == 108 / n);
        std::array<unsigned, 108> seen{};
        for (size_t record = 0; record < n; ++record) {
          for (size_t i = 0; i < g.extent; ++i) {
            auto element = g.observation(record, i);
            REQUIRE(g.record(element) == record && g.position(element) < seen.size());
            REQUIRE(g.point(element) < 18 && element.site < 6);
            ++seen[g.position(element)];
          }
          size_t pos = 0;
          for (size_t i = 0; i < g.partitions; ++i) {
            Interval range;
            REQUIRE(g.slice(record * g.partitions + i, range) == Status::ok);
            REQUIRE(range.begin == pos && range.end > pos);
            pos = range.end;
          }
          REQUIRE(!g.partitions || pos == g.extent);
        }
        for (size_t i = 0; i < seen.size(); ++i) {
          REQUIRE(seen[i] == 1);
          auto element = g.element(i);
          REQUIRE(element.channel == (i / 6) % 6 && element.batch == i / 36);
          size_t index = layout ? 36 * (i / 36) + 6 * (i % 6) + (i / 6) % 6 : i;
          REQUIRE(g.position(element) == index);
        }
        Interval range;
        REQUIRE(g.slice(g.partials(), range) == Status::invalid_argument);
      }
    }
  }
}

void variance() {
  for (size_t count = 2; count <= 40; ++count) {
    detail::Record record;
    record.count = count;
    record.mean = {2.0, 0x1p-60};
    record.variance = {1.0, 0x1p-60};
    record.inverse = 1;
    NEAR(record.unbiased().value(), double(count)/(count-1), 0, 1e-15);
    NEAR(record.centered(2).value(), -0x1p-60, 0, 0);
    detail::Running running;
    REQUIRE(running.include(record) == Status::ok);
    NEAR(running.blend(-2, running.mean, .5), 0x1p-61, 0, 0);
    detail::Projection projection;
    projection.mean = {17};
    projection.covariance = {0};
    NEAR(projection.apply(record, {}, {19}, 1e-20, true), 2, 0, 1e-15);
    double bytes[7];
    aigpu::kernels::Span<double> buffer{bytes, 7};
    REQUIRE(record.save(buffer, 0, count) == Status::ok);
    detail::Record copy;
    REQUIRE(detail::Record::load(buffer, 0, count, copy) == Status::ok);
    REQUIRE(copy.mean.high == 2 && copy.mean.low == 0x1p-60 && copy.count == count);
    REQUIRE(detail::Record::load(buffer, 1, count, copy) == Status::insufficient_storage);
    REQUIRE(detail::Record::load(buffer, 0, count - 1, copy) == Status::malformed);
    bytes[0] -= .5;
    REQUIRE(detail::Record::load(buffer, 0, count, copy) == Status::malformed);

    detail::Partial partial{double(count), record.mean, record.variance, {42, .5}};
    REQUIRE(partial.save(buffer, 7, 0) == Status::ok);
    REQUIRE(partial.save(buffer, 6, 0) == Status::invalid_argument);
    REQUIRE(detail::Partial::load(buffer, 7, 1, count, partial) == Status::insufficient_storage);
    REQUIRE(detail::Partial::load(buffer, 7, 0, count, partial) == Status::ok);
    REQUIRE(partial.gradient.value() == 42.5);
    bytes[6] = std::numeric_limits<double>::infinity();
    REQUIRE(detail::Partial::load(buffer, 7, 0, count, partial) == Status::malformed);
    REQUIRE(detail::Partial::load(buffer, 5, 0, count, partial) == Status::ok);
    REQUIRE(!partial.gradient.value());
    bytes[0] = 0x1p64;
    REQUIRE(detail::Partial::load(buffer, 5, 0, SIZE_MAX, partial) == Status::malformed);
    REQUIRE(detail::Record::load(buffer, 0, SIZE_MAX, copy) == Status::malformed);
  }
}

struct Capture {
  std::vector<std::string> calls;

  template <typename T>
  Outcome run(const T& pass) {
    Invocation call = invocation(pass);
    calls.emplace_back(call.entry);
    REQUIRE(pass.tasks() > 0);
    return {};
  }
};

void work() {
  for (bool frozen : {false, true}) {
    for (uint32_t mask = 0; mask < (frozen ? 64U : 16U); ++mask) {
      auto m = sample();
      if (frozen) {
        m.config.mode = AIGPU_CHANNEL_FROZEN;
        m.config.momentum = 0;
        m.config.partitions = 0;
      }
      m.config.gradients = mask;
      Sizes s{};
      REQUIRE(Bridge::requirements(m.config, s).success());
      REQUIRE(s.result_elements == 108 && s.saved_elements == 6);
      REQUIRE(s.reduction_elements == 18 && s.updated_elements == (frozen ? 0U : 6U));
      size_t words = mask & 1 ? 7 : 5;
      REQUIRE(s.partial_bytes == (frozen ? 0 : 30 * 8 * words));
      size_t publications = 108 + 12 + 2 * s.updated_elements;
      for (size_t i = 0; i < 6; ++i) {
        if (mask & (1U << i)) {
          publications += s.elements[i];
        }
      }
      REQUIRE(s.staging_bytes == 4 * publications);
      size_t gradient = m.need_gradient() ? 108 : 0;
      REQUIRE(s.workspace_bytes == s.partial_bytes + 8 * (36 + gradient + (m.project() ? 24 : 0)));
      Capture capture;
      REQUIRE(execute(capture, Data{m}).success());
      REQUIRE(capture.calls.front() == (frozen ? "aigpu_channel_resolve" : "aigpu_channel_moments"));
      size_t passes = 2 + !frozen + 3 * m.project() + detail::Parameters::required(m);
      REQUIRE(capture.calls.size() == passes);
    }
  }
}

void invalid() {
  auto reject = [](auto edit) {
    Model model = sample();
    edit(model.config);
    Plan plan;
    REQUIRE(Plan::describe(model, plan) != Status::ok && !plan.ready());
  };
  reject([](Config& c) { c.epsilon = 0; });
  reject([](Config& c) { c.epsilon = std::numeric_limits<float>::quiet_NaN(); });
  reject([](Config& c) { c.momentum = 1.25f; });
  reject([](Config& c) { c.optional = 14; });
  reject([](Config& c) { c.optional = 30; });
  reject([](Config& c) { c.gradients = 16; });
  reject([](Config& c) { c.mode = 4; });
  reject([](Config& c) { c.groups = 1; });
  reject([](Config& c) { c.controls |= AIGPU_CHANNEL_RMS; });
  reject([](Config& c) { c.activation = 5; });
  reject([](Config& c) { c.mode = AIGPU_CHANNEL_GROUP; c.groups = 2; });
  reject([](Config& c) {
    c.mode = AIGPU_CHANNEL_GROUP;
    c.groups = 4;
    c.optional = 14;
    c.momentum = 0;
  });
  reject([](Config& c) { c.mode = AIGPU_CHANNEL_FROZEN; c.momentum = 0; });
  reject([](Config& c) { c.partitions = 0; });
  reject([](Config& c) { c.partitions = 19; });
  reject([](Config& c) { c.rank = 1; });
  reject([](Config& c) { c.input[0] = 0; });
  reject([](Config& c) { c.input[0] = c.input[1] = UINT32_MAX; });
  reject([](Config& c) { c.channels = c.batches = UINT32_MAX; });
}

} // namespace

int main() {
  geometry();
  variance();
  work();
  invalid();
  return check::done("Image partitions, centered arithmetic, scope checks and pass selection");
}
