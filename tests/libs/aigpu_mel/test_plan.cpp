// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/mel/runner.hpp"
#include "check.hpp"

#include <limits>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::mel;
using aigpu::kernels::Status;

Model sample() {
  Model m;
  m.config = {3, 13, 401, 40, 13, 2, 3, AIGPU_MEL_SLANEY, AIGPU_MEL_LOG10,
              AIGPU_MEL_AREA | AIGPU_MEL_ORTHO, 16000, 20, 8000, 2, 1e-10f, 8, .25f, 1, 0, 0};
  return m;
}

void intervals() {
  Model m = sample();
  auto& c = m.config;
  std::vector<double> records(3*m.bins());
  for (c.mode = 0; c.mode < AIGPU_MEL_CUSTOM; ++c.mode) {
    detail::Scale scale(c);
    REQUIRE(scale.frequency(0) == c.low && scale.frequency(41) == c.high);
    for (c.flags = 0; c.flags <= AIGPU_MEL_AREA; c.flags += AIGPU_MEL_AREA) {
      REQUIRE(detail::Triangles(m).build(records.data(), m.bins()) == Status::ok);
      for (size_t k = 0; k < m.bins(); ++k) {
        detail::Segment segment;
        REQUIRE(detail::Segment::load(records.data()+3*k, 40, segment) == Status::ok);
        double hz = double(c.sample_rate)*k/c.fft;
        for (size_t i = 0; i < c.bands; ++i) {
          double left = scale.frequency(i);
          double mid = scale.frequency(i+1);
          double right = scale.frequency(i+2);
          double x = std::max(0., std::min((hz-left)/(mid-left), (right-hz)/(right-mid)));
          if (m.has(AIGPU_MEL_AREA)) {
            x *= 2 / (right-left);
          }
          NEAR(segment.weight(i), x, 1e-15, 1e-14);
        }
      }
    }
  }
  detail::Segment segment;
  for (double index : {-1., .25, 41., std::numeric_limits<double>::infinity()}) {
    double row[] = {index, 0, 0};
    REQUIRE(detail::Segment::load(row, 40, segment) == Status::malformed);
  }
  double row[] = {0, 1, 0};
  REQUIRE(detail::Segment::load(row, 40, segment) == Status::malformed);
  row[0] = 40;
  row[2] = 1;
  REQUIRE(detail::Segment::load(row, 40, segment) == Status::malformed);
}

void slopes() {
  for (size_t frames : {1, 2, 7, 41}) {
    for (size_t radius = 1; radius <= 64; ++radius) {
      detail::Delta d{frames, 3, radius};
      std::vector<double> x(3*frames);
      std::vector<double> buffer(6*frames);
      detail::Sums transpose{buffer.data()};
      for (size_t i = 0; i < x.size(); ++i) {
        x[i] = std::cos(i);
      }
      double left = 0;
      for (size_t i = 0; i < x.size(); ++i) {
        double g = std::sin(i);
        left += g*d.slope(x.data(), i/3, i%3);
        d.scatter(transpose, i/3, i%3, g);
      }
      double right = 0;
      for (size_t i = 0; i < x.size(); ++i) {
        right += x[i]*transpose.get(i).value();
      }
      NEAR(left, right, 2e-14, 1e-13);
    }
  }
}

struct Recorder {
  size_t count = 0;
  size_t elements = 0;
  std::string last;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& pass) {
    REQUIRE(pass.tasks());
    ++count;
    elements += pass.elements();
    last = invocation(pass).entry;
    return {};
  }
};

void schedules() {
  Model m = sample();
  auto& c = m.config;
  for (c.flags = 0; c.flags < 256; ++c.flags) {
    for (c.order = 0; c.order < 3; ++c.order) {
      c.radius = c.order ? 6 : 0;
      for (c.mode = 0; c.mode <= AIGPU_MEL_CUSTOM; ++c.mode) {
        c.low = 0;
        c.sample_rate = m.custom() ? 0 : 16000;
        c.high = c.sample_rate/2;
        bool invalid = m.custom() ? m.has(AIGPU_MEL_AREA) : m.has(AIGPU_MEL_D_FILTER);
        Sizes sizes;
        REQUIRE(Bridge::requirements(c, sizes).success() != invalid);
        if (invalid) {
          continue;
        }
        REQUIRE(sizes.bins == 201 && sizes.channels == 13);
        REQUIRE(sizes.table_bytes == 8*(13*40 + (m.custom() ? 0 : 201*3)));
        REQUIRE(sizes.result_elements == 3*13*(1+c.order)*13);
        REQUIRE(sizes.upstream_elements == (m.gradients() ? sizes.result_elements : 0));
        REQUIRE(bool(sizes.feature_bytes) == bool(c.order));
        REQUIRE(sizes.workspace_bytes == sizes.table_bytes + sizes.energy_bytes
                + sizes.feature_bytes + sizes.adjoint_bytes);
        Recorder recorder;
        REQUIRE(Interface::evaluate(recorder, Data{m}).success());
        REQUIRE(recorder.count == 2u+m.has(AIGPU_MEL_D_FILTER));
        REQUIRE(recorder.last == (m.has(AIGPU_MEL_D_FILTER)
                                 ? "aigpu_mel_filter_gradient" : "aigpu_mel_process"));
        REQUIRE(recorder.elements*4 == sizes.staging_bytes);
      }
    }
  }
}

void invalid() {
  auto fail = [](auto change) {
    Model m = sample();
    change(m.config);
    Plan layout;
    REQUIRE(Plan::describe(m, layout) != Status::ok && !layout.ready());
  };
  fail([](Config& c) { c.batches = 0; });
  fail([](Config& c) { c.fft = 0; });
  fail([](Config& c) { c.frames = 0; });
  fail([](Config& c) { c.bands = c.cepstra-1; });
  fail([](Config& c) { c.low = -1; });
  fail([](Config& c) { c.high = c.low; });
  fail([](Config& c) { c.sample_rate = 15999; });
  fail([](Config& c) { c.mode = 4; });
  fail([](Config& c) { c.compression = 5; });
  fail([](Config& c) { c.radius = 0; });
  fail([](Config& c) { c.radius = 65; });
  fail([](Config& c) { c.order = 3; });
  fail([](Config& c) { c.minimum = 0; });
  fail([](Config& c) { c.power = .5; });
  fail([](Config& c) { c.cepstra = 0; });
  fail([](Config& c) { c.bias = std::numeric_limits<float>::quiet_NaN(); });
  fail([](Config& c) { c.batches = c.frames = UINT32_MAX; });
  fail([](Config& c) { c.cepstra = c.bands = UINT32_MAX; });
}

} // namespace

int main() {
  intervals();
  slopes();
  schedules();
  invalid();
  return check::done("Mel triangle supports, delta transposes, requests and storage");
}
