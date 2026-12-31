// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/cross/runner.hpp"
#include "check.hpp"

#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::cross;
using aigpu::kernels::Status;

Model sample() {
  Model m;
  m.config = {3, 5, 7, 8, 9, 10, 6, 2, 4, 3, 0xffc0, 0xffff, 127,
              3, 1, -1, .5f, 2, 1e-5f, 1.25f};
  return m;
}

void geometry() {
  auto m = sample();
  for (uint32_t shared : {0u, 1u}) {
    m.config.controls = (m.config.controls & ~1u) | shared;
    Geometry g;
    REQUIRE(Geometry::describe(m.config, g) == Status::ok);
    REQUIRE(g.k.tokens == (shared ? 7 : 21));
    REQUIRE(g.v.tokens == g.k.tokens);
    REQUIRE(g.q.weight(3, 1, 5) == (3*4+1)*8+5);
    REQUIRE(g.k.feature(1, 2) == 6);
    REQUIRE(g.v.feature(1, 2) == 5);
    for (size_t row = 0; row < g.q.rows(); ++row) {
      auto query = g.decode(row);
      REQUIRE(g.row(query) == row && g.token(query) == row/6);
      REQUIRE(query.position == row/6%5);
      REQUIRE(query.batch == row/30);
      for (size_t k = 0; k < 7; ++k) {
        size_t kv = g.kv_row(query, k);
        size_t token = kv / 2;
        REQUIRE(token == (shared ? k : query.batch*7 + k));
        REQUIRE(kv % 2 == query.head/3);
        auto batches = g.batches_for(token);
        auto heads = g.heads_for(kv % 2);
        REQUIRE(heads.begin <= query.head && query.head < heads.end);
        REQUIRE(batches.begin <= query.batch && query.batch < batches.end);
        REQUIRE(batches.end - batches.begin == (shared ? 3 : 1));
      }
    }
  }
}

void masks() {
  auto m = sample();
  auto g = m.geometry();
  for (int32_t origin : {INT32_MIN, -8, -1, 0, 1, 2, 7, INT32_MAX}) {
    m.config.offset = origin;
    for (uint32_t left : {0u, 2u, UINT32_MAX-1, UINT32_MAX}) {
      m.config.left = left;
      for (uint32_t right : {1u, 3u, UINT32_MAX-1, UINT32_MAX}) {
        m.config.right = right;
        auto masks = detail::Masks::bind(Data{m});
        for (size_t t = 0; t < 5; ++t) {
          Query q{1, t, 0};
          auto selected = masks.window(q);
          REQUIRE(selected.begin <= selected.end && selected.end <= 7);
          for (size_t k = 0; k < 7; ++k) {
            int64_t delta = int64_t(k) - (int64_t(t) + origin);
            REQUIRE(masks.distance(q, k) == delta);
            bool match = (left == UINT32_MAX || delta >= -int64_t(left))
                      && (right == UINT32_MAX || delta <= int64_t(right));
            REQUIRE(match == (selected.begin <= k && k < selected.end));
            REQUIRE(masks.include(q, k) && masks.dropout(g.row(q), k) == 1);
          }
        }
      }
    }
  }
}

void records() {
  double values[6]{};
  aigpu::kernels::Span<double> storage{values, 6};
  detail::Row empty;
  REQUIRE(empty.write(storage, 0) == Status::ok);
  REQUIRE(empty.write(storage, 2) == Status::insufficient_storage);
  REQUIRE(!empty.probability({}));
  detail::Row result;
  result.mass.add(1);
  result.mass.add(0x1p-75);
  REQUIRE(result.write(storage, 1) == Status::ok);
  REQUIRE(detail::Row::read(storage, 1, result) == Status::ok);
  REQUIRE(result.mass.low == 0x1p-75);
  REQUIRE(detail::Row::read(storage, 2, result) == Status::insufficient_storage);
  values[3] = std::numeric_limits<double>::quiet_NaN();
  REQUIRE(detail::Row::read(storage, 1, result) == Status::malformed);
  values[1] = .5;
  REQUIRE(detail::Row::read(storage, 0, result) == Status::malformed);
  detail::Score score{0, 24};
  score.soften(1);
  REQUIRE(score.value == 1);
  NEAR(score.slope, 4*std::exp(-48.), 0, 1e-14);
  REQUIRE(result.derivative({}, 1, {0x1p75}, {0x1p75}) == 1);

  float x[] = {1, 3};
  detail::Input input{{x, 2}, {}, storage, 2, .01f};
  REQUIRE(input.prepare(1) == Status::insufficient_storage);
  REQUIRE(input.prepare(0) == Status::ok);
  aigpu::dnn::qkv::Normal stats;
  REQUIRE(input.statistics(1, stats) == Status::insufficient_storage);
  REQUIRE(input.statistics(0, stats) == Status::ok);
  REQUIRE(stats.anchor == 1 && stats.squares == 10);
  values[3] = .5;
  REQUIRE(input.statistics(0, stats) == Status::malformed);
  values[3] = 0x1p55;
  REQUIRE(input.statistics(0, stats) == Status::malformed);
}

struct Trace {
  std::vector<std::string> calls;
  size_t elements = 0;
  size_t reject = 0;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    auto call = invocation(pass);
    REQUIRE(pass.tasks() > 0);
    calls.emplace_back(call.entry);
    elements += pass.elements();
    if (reject == calls.size()) {
      return {Status::nonfinite, call.stage};
    }
    return {};
  }
};

void schedules() {
  auto m = sample();
  for (uint32_t bit = 0; bit < 16; ++bit) {
    for (uint32_t options = 0; options < 256; ++options) {
      m.config.controls = options;
      m.config.epsilon = options & 6 ? 1e-6f : 0;
      m.config.multiplier = options & 64 ? 2 : 0;
      m.config.optional = 0xf3c0 | ((options & 6) << 9);
      m.config.gradients = Model::bit(bit) & (m.config.optional | 63);
      Sizes s;
      REQUIRE(Bridge::requirements(m.config, s).success());
      bool shared = options & AIGPU_CROSS_SHARED;
      size_t q = 15*6*4;
      size_t kv = (shared ? 7 : 21)*2*(4+3);
      REQUIRE(s.elements[0] == 15*8);
      REQUIRE(s.elements[1] == (shared ? 7 : 21)*9);
      REQUIRE(s.elements[5] == 10*6*3);
      REQUIRE(s.result_elements == 15*10);
      REQUIRE(s.query_bytes == (options & 8 ? 15 : 0));
      REQUIRE(s.key_bytes == (options & 16 ? 21 : 0));
      REQUIRE(s.visible_bytes == (options & 32 ? 105 : 0));
      REQUIRE(s.keep_bytes == (options & 64 ? 630 : 0));
      REQUIRE(s.projection_bytes == (m.cache() ? 8*(q+kv) : 0));
      REQUIRE(s.context_bytes == 16*15*6*3);
      REQUIRE(s.workspace_bytes == s.context_bytes+s.projection_bytes+s.adjoint_bytes+s.row_bytes);
      Trace trace;
      REQUIRE(execute(trace, Data{m}).success());
      REQUIRE(4*trace.elements == s.staging_bytes);
      REQUIRE(trace.elements == s.result_elements + s.elements[bit]);
      REQUIRE(trace.calls.front() == (m.cache() || (options & 6)
                                       ? "aigpu_cross_encode" : "aigpu_cross_attend"));
      if (m.wants(AIGPU_CROSS_X_GAIN) || m.wants(AIGPU_CROSS_MEMORY_GAIN)) {
        REQUIRE(trace.calls.back() == "aigpu_cross_gains");
      }
    }
  }

  m = sample();
  for (size_t i = 1; i <= 8; ++i) {
    Trace trace;
    trace.reject = i;
    REQUIRE(!execute(trace, Data{m}).success());
    REQUIRE(trace.calls.size() == i);
  }
}

void invalid() {
  auto reject = [](auto edit) {
    auto m = sample();
    edit(m.config);
    Plan plan;
    REQUIRE(Plan::describe(m, plan) != Status::ok && !plan.ready());
  };
  reject([](Config& c) { c.groups = 4; });
  reject([](Config& c) { c.groups = 0; });
  reject([](Config& c) { c.batches = c.keys = c.memory = UINT32_MAX; });
  reject([](Config& c) { c.batches = c.queries = UINT32_MAX; });
  reject([](Config& c) { c.output = c.heads = c.values = UINT32_MAX; c.groups = 1; });
  reject([](Config& c) { c.input = 0; });
  reject([](Config& c) { c.epsilon = 0; });
  reject([](Config& c) { c.scale = 0; });
  reject([](Config& c) { c.cap = -1; });
  reject([](Config& c) { c.multiplier = .5f; });
  reject([](Config& c) { c.controls = 0; });
  reject([](Config& c) { c.controls = 256; });
  reject([](Config& c) { c.gradients = 65536; });
  reject([](Config& c) { c.optional = 1; });
  reject([](Config& c) { c.scale = std::numeric_limits<float>::quiet_NaN(); });
}

} // namespace

int main() {
  geometry();
  masks();
  records();
  schedules();
  invalid();
  return check::done("Grouped cross-attention geometry, records, windows and selective schedules");
}
