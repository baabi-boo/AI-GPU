// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/triplet/runner.hpp"
#include "check.hpp"

#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::triplet;
using aigpu::kernels::Status;

void graph() {
  double offsets[5]{};
  double cursor[4]{};
  double items[12]{};
  detail::Adjacency a{offsets, cursor, items, 4, 12};
  detail::Tuple t{{1, 0, 3}, false, 3, 1, 2, 1};
  REQUIRE(t.present() && t.valid(4) && !t.valid(3));
  a.clear();
  a.count(t);
  REQUIRE(offsets[0] == 0 && offsets[1] == 1 && offsets[2] == 1 && offsets[3] == 0);
  t.rows[1] = 3;
  REQUIRE(!t.valid(4));
  aigpu::kernels::Interval span;
  REQUIRE(a.range(0, span) == Status::ok && span.begin == 0 && span.end == 1);
  REQUIRE(a.range(4, span) == Status::invalid_argument);
  REQUIRE(a.range(2, span) == Status::malformed);
  offsets[3] = 1.5;
  REQUIRE(a.range(2, span) == Status::malformed);
  offsets[3] = 13;
  REQUIRE(a.range(2, span) == Status::malformed);
  detail::Distance near{{0x1p160, 1}}, far{{0x1p160, 4}};
  REQUIRE(near.finish(1) == Status::ok && far.finish(1) == Status::ok);
  REQUIRE(near.value == far.value && near.compare(far) < 0);
  REQUIRE(far.minus(near, 1).value() == 3*0x1p-81);
  near.accumulated = {-1, 0};
  REQUIRE(near.finish(1) == Status::overflow);
}

struct Recorder {
  std::vector<std::string> names;
  size_t writes = 0;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    REQUIRE(pass.tasks() > 0);
    names.push_back(invocation(pass).entry);
    writes += pass.elements();
    return {};
  }
};

void plans() {
  Model m;
  auto& s = m.config;
  s = {30, 7, 30, 0, 0, 0, 0, 0, 0, 0};
  for (s.mining = 0; s.mining < 4; ++s.mining) {
    s.items = s.mining ? 30 : 17;
    for (s.flags = 0; s.flags < 128; ++s.flags) {
      s.epsilon = s.flags%2 ? 1e-5f : 0;
      for (s.gradients = 0; s.gradients < 16; ++s.gradients) {
        bool reject = (!s.mining && (s.flags & 48)) || ((s.gradients & 2) && !(s.flags & 1))
                   || ((s.gradients & 4) && !(s.flags & 2));
        Sizes info;
        REQUIRE(Bridge::requirements(s, info).success() != reject);
        if (!reject) {
          REQUIRE(info.workspace_bytes == info.normalization_bytes + info.selection_bytes
                  + info.adjoint_bytes + info.incidence_bytes);
          REQUIRE(info.tuple_elements == (s.mining ? 0 : 51));
          REQUIRE(info.incidence_bytes == (s.gradients & 1 ? (61 + 3*s.items)*8 : 0));
          Recorder recorder;
          REQUIRE(Interface::evaluate(recorder, Data{m}).success());
          REQUIRE(recorder.names.size() == 3u + bool(s.gradients & 3));
          REQUIRE(recorder.names[1] == "aigpu_triplet_select");
          REQUIRE(recorder.writes*4 == info.staging_bytes);
        }
      }
    }
  }
  auto bad = [](auto modify) {
    Config s{10, 40, 10, 2, 1, 1, 127, 15, 0, 1};
    Sizes info;
    modify(s);
    REQUIRE(!Bridge::requirements(s, info).success());
  };
  bad([](Config& s) { s.rows = 0; });
  bad([](Config& s) { s.rows = 9; });
  bad([](Config& s) { s.reduction = 3; });
  bad([](Config& s) { s.distance = 3; });
  bad([](Config& s) { s.mining = 4; });
  bad([](Config& s) { s.temperature = -1; });
  bad([](Config& s) { s.epsilon = std::numeric_limits<float>::quiet_NaN(); });
  bad([](Config& s) { s.items = s.rows = 16777217; });
  bad([](Config& s) { s.flags = 3; s.items = s.rows = s.features = UINT32_MAX; });
}

} // namespace

int main() {
  graph();
  plans();
  return check::done("Triplet incidence bounds, metric comparisons and launch plans");
}
