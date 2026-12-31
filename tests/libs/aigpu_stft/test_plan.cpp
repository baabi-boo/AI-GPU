// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/stft/runner.hpp"
#include "check.hpp"

#include <complex>
#include <limits>
#include <random>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::stft;
using aigpu::kernels::Status;
using Complex = std::complex<long double>;

void transform(size_t n) {
  Transform shape;
  REQUIRE(Transform::describe(n, shape) == Status::ok);
  REQUIRE(shape.convolution() == bool(n & (n-1)));
  if (shape.convolution()) {
    REQUIRE(shape.extent >= 2*n-1 && shape.extent < 4*n);
    REQUIRE(shape.chirps() == n && shape.kernel() == shape.extent);
  } else {
    REQUIRE(shape.extent == n && !shape.chirps() && !shape.kernel());
  }
  std::vector<double> roots(2*shape.roots());
  std::vector<double> chirp(2*shape.chirps());
  std::vector<double> kernel(2*shape.kernel());
  std::vector<double> work(2*shape.extent, std::numeric_limits<double>::quiet_NaN());
  detail::Fourier f{shape, {roots.data()}, {chirp.data()}, {kernel.data()}};
  detail::Vector vector{work.data()};
  f.prepare();
  std::mt19937 rng(unsigned(n+127));
  std::uniform_real_distribution<double> random(-1, 1);
  std::vector<Complex> input;
  for (size_t i = 0; i < n; ++i) {
    double a = random(rng);
    double b = random(rng);
    vector.set(i, {a, b});
    input.emplace_back(a, b);
  }
  f.apply(vector, false);
  long double tau = 2 * std::acos(-1.L);
  for (size_t k = 0; k < n; ++k) {
    Complex value;
    for (size_t j = 0; j < n; ++j) {
      value += input[j] * std::polar(1.L, -tau*(k*j % n)/n);
    }
    NEAR(vector.get(k).real, double(value.real()), 1e-13, 2e-14);
    NEAR(vector.get(k).imag, double(value.imag()), 1e-13, 2e-14);
  }
  f.apply(vector, true);
  for (size_t j = 0; j < n; ++j) {
    NEAR(vector.get(j).real/n, double(input[j].real()), 5e-15, 1e-15);
    NEAR(vector.get(j).imag/n, double(input[j].imag()), 5e-15, 1e-15);
  }
}

void tables() {
  Transform s;
  REQUIRE(Transform::describe(0, s) == Status::invalid_shape);
  REQUIRE(Transform::describe(1 << 20, s) == Status::ok);
  REQUIRE(Transform::describe((1 << 20) - 1, s) == Status::ok && s.extent == (1 << 21));
  REQUIRE(Transform::describe((1 << 20) + 1, s) == Status::invalid_shape);
  for (size_t n = 1; n < 66; ++n) {
    transform(n);
  }
  transform(97);
  transform(256);
  transform(503);
  for (size_t n = 2; n < 65; ++n) {
    for (bool symmetric : {false, true}) {
      size_t period = n - symmetric;
      for (size_t i = 0; i < n; ++i) {
        double angle = 2*std::acos(-1.)*i/period;
        double a = std::cos(angle);
        double b = std::cos(2*angle);
        double c = std::cos(3*angle);
        double expected[] = {1, .5*(1-a), .54-.46*a, .42-.5*a+.08*b,
                             .35875-.48829*a+.14128*b-.01168*c,
                             1-std::abs(2.*i/period-1)};
        for (uint32_t mode = 0; mode < AIGPU_STFT_CUSTOM; ++mode) {
          double value = detail::taper(mode, n, symmetric, i);
          NEAR(value, expected[mode], 2e-15, 0);
          REQUIRE(value == detail::taper(mode, n, symmetric, (period-i)%period));
        }
      }
    }
  }
  for (int i = -100; i < 100; ++i) {
    size_t reflected[] = {0, 1, 2, 3, 2, 1};
    REQUIRE(detail::extend(AIGPU_STFT_REFLECT, 4, i) == reflected[(i+102)%6]);
    REQUIRE(detail::extend(AIGPU_STFT_CIRCULAR, 4, i) == size_t((i+100)%4));
    REQUIRE(detail::extend(AIGPU_STFT_BORDER, 4, i) == (i < 0 ? 0u : i > 3 ? 3u : size_t(i)));
    REQUIRE(detail::extend(AIGPU_STFT_ZERO, 4, i) == (i < 0 || i > 3 ? SIZE_MAX : size_t(i)));
    REQUIRE(detail::extend(AIGPU_STFT_REFLECT, 1, i) == 0);
    REQUIRE(detail::extend(AIGPU_STFT_BORDER, 0, i) == SIZE_MAX);
  }
}

struct Recorder {
  std::vector<std::string> calls;
  size_t elements = 0;

  template <typename Pass>
  aigpu::dnn::batch::Outcome run(const Pass& op) {
    REQUIRE(op.tasks());
    calls.emplace_back(invocation(op).entry);
    elements += op.elements();
    return {};
  }
};

Model model() {
  Model m;
  m.config = {2, 427, 64, 11, 51, AIGPU_STFT_HANN, AIGPU_STFT_ZERO, 0, 0, 0, {0, 0}};
  return m;
}

void sizes() {
  Model m = model();
  auto& c = m.config;
  for (c.flags = 0; c.flags < 2048; ++c.flags) {
    bool custom = c.flags & AIGPU_STFT_D_WINDOW;
    c.mode = custom ? AIGPU_STFT_CUSTOM : AIGPU_STFT_HANN;
    Sizes info;
    bool bad = (custom && m.has(AIGPU_STFT_SYMMETRIC))
            || (!m.inverse() && m.has(AIGPU_STFT_ALLOW_GAPS));
    REQUIRE(Bridge::requirements(c, info).success() != bad);
    if (bad) {
      continue;
    }
    REQUIRE(info.workspace_bytes == info.table_bytes + info.transform_bytes + info.overlap_bytes);
    REQUIRE(info.transform_bytes == 2*64*16);
    REQUIRE(info.frames == (m.has(AIGPU_STFT_CENTER) ? (m.has(AIGPU_STFT_PAD_END) ? 40 : 39) : 34));
    REQUIRE(info.signal_elements == 854);
    REQUIRE(info.spectrum_elements == 4*info.frames*info.bins);
    REQUIRE(info.upstream_elements == (m.gradients() ? info.output_elements : 0));
    Recorder r;
    REQUIRE(Interface::evaluate(r, Data{m}).success());
    REQUIRE(r.calls.size() == 2u + custom);
    REQUIRE(r.calls[0] == "aigpu_stft_prepare" && r.calls[1] == "aigpu_stft_process");
    REQUIRE(r.elements * 4 == info.staging_bytes);
  }
}

void guards() {
  auto reject = [](auto change) {
    Model m = model();
    change(m.config);
    Plan layout;
    REQUIRE(Plan::describe(m, layout) != Status::ok && !layout.ready());
  };
  reject([](Config& c) { c.flags = 2048; });
  reject([](Config& c) { c.samples = 1; });
  reject([](Config& c) { c.batches = 0; });
  reject([](Config& c) { c.hop = 0; });
  reject([](Config& c) { c.fft = 0; });
  reject([](Config& c) { c.fft = 1048577; });
  reject([](Config& c) { c.window = c.fft+1; });
  reject([](Config& c) { c.window = 0; });
  reject([](Config& c) { c.mode = AIGPU_STFT_CUSTOM+1; });
  reject([](Config& c) { c.padding = 4; });
  reject([](Config& c) { c.flags = AIGPU_STFT_INVERSE; c.padding = 1; });
  reject([](Config& c) { c.flags = AIGPU_STFT_D_WINDOW; });
  reject([](Config& c) { c.preemphasis = 1.25; });
  reject([](Config& c) { c.minimum = 1; });
  reject([](Config& c) { c.minimum = std::numeric_limits<float>::infinity(); });
  reject([](Config& c) { c.reserved[1] = 1; });
  reject([](Config& c) { c.batches = c.samples = UINT32_MAX; });
}

} // namespace

int main() {
  tables();
  sizes();
  guards();
  return check::done("Fourier references, window symmetry, storage and request validation");
}
