// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/cooperative.hpp"
#include "tensor_fixture.hpp"

#include <limits>

using namespace tensor_fixture;
using namespace aigpu::dnn;

namespace {

constexpr Layout rows = Layout::row_major;
constexpr Layout cols = Layout::column_major;
constexpr size_t m = 4;
constexpr size_t n = 9;
const q::Shape shape{m, n, rows, {q::Format::f32}};

struct Sample {
  std::vector<float> x = signal(m * n, 51);
  std::vector<float> bias = signal(m * n, 13);
  std::vector<float> dy = signal(m * n, 9);
  std::vector<float> offset = signal(n, 20);
  std::vector<float> scale{0.25f, 1, 1.5f, 2};
  std::vector<Segment> windows{{0,n}, {2,5}, {0,0}, {7,2}};
  std::vector<uint8_t> mask{0xa9,1,0, 0xb7,1,0, 0xff,1,0, 0x80,0,0};
  Representation kind;
  double cap;
  static constexpr float factor = 0.5f;

  bool seen(size_t row, size_t col) const {
    auto window = windows[row];
    return col >= window.first && col < window.first + window.count &&
           (mask[3 * row + col / 8] & (1 << (col % 8)));
  }

  double objective(std::vector<float>* output = nullptr) const {
    double total = 0;
    for (size_t row = 0; row < m; ++row) {
      double weights[n]{};
      double sum = 0;
      for (size_t col = 0; col < n; ++col) {
        if (seen(row, col)) {
          size_t i = row * n + col;
          double score = double(x[i]) * factor * scale[row] + offset[col] + bias[i];
          weights[col] = std::exp(cap ? cap * std::tanh(score / cap) : score);
          sum += weights[col];
        }
      }
      for (size_t j = 0; j < n; ++j) {
        if (!seen(row, j)) {
          continue;
        }
        double value = weights[j] / sum;
        if (kind == Representation::logarithm) {
          value = std::log(value);
        }
        size_t i = row * n + j;
        total += value * dy[i];
        if (output) {
          output->at(i) = value;
        }
      }
    }
    return total;
  }

  void numerical(std::vector<float>& values, const Pitched& actual) {
    auto gradients = actual.packed().values();
    for (size_t i = 0; i < values.size(); ++i) {
      constexpr double h = 1.0 / 1024;
      float old = values[i];
      values[i] = old + h;
      double high = objective();
      values[i] = old - h;
      double low = objective();
      values[i] = old;
      NEAR(gradients[i], (high - low) / (2 * h), 2e-6, 3e-6);
    }
  }

  void verify(Representation representation, float limit) {
    kind = representation;
    cap = limit;
    Pitched raw(shape), shifted({m,n,cols,{q::Format::bf16}}), gradient(shape);
    x = raw.fill(x);
    bias = shifted.fill(bias);
    dy = gradient.fill(dy);
    std::vector<SoftmaxRecord> records(m);
    Pitched y(shape), dx(shape), db(shape);
    Logits scores{raw.tensor(), shifted.tensor(), location(offset), location(scale),
                  {location(windows), location(mask), 3}, factor, limit};
    Softmax op{scores, y.output(), location(records), kind};
    Metrics metrics;
    REQUIRE(t::run_host(op, 3, metrics) == Status::ok);
    REQUIRE(metrics.elements == m * n);
    REQUIRE(records[2].sum.count == 0 && records[2].sum.argmax == UINT32_MAX);
    REQUIRE(records[3].sum.count == 1 && records[3].sum.argmax == 7);
    std::vector<float> expected(m * n);
    objective(&expected);
    y.expect(expected, 1e-7, 1e-6);
    SoftmaxBackward back{scores, gradient.tensor(), dx.output(), db.output(), op.state, kind};
    REQUIRE(t::run_host(back, 7, metrics) == Status::ok);
    numerical(x, dx);
    numerical(bias, db);
    auto derivative = dx.packed().values();
    auto bias_derivative = db.packed().values();
    records[0].sum.mass = 0;
    REQUIRE(t::run_host(back, 1, metrics) == Status::malformed);
    back.state = {};
    REQUIRE(t::run_host(back, 1, metrics) == Status::ok);
    dx.expect(derivative);
    for (uint32_t width : {1u, 2u, 4u, 8u, 16u, 32u}) {
      REQUIRE(t::run_host(WarpSoftmax{op, width}, 3 * width, metrics) == Status::ok);
      y.expect(expected, 1e-7, 1e-6);
      for (bool saved : {false, true}) {
        back.state = saved ? op.state : Buffer{};
        REQUIRE(t::run_host(WarpSoftmaxBackward{back, width}, 2 * width, metrics) == Status::ok);
        REQUIRE(metrics.elements == 2 * m * n);
        dx.expect(derivative, 1e-6, 2e-6);
        db.expect(bias_derivative, 3e-6, 2e-6);
      }
    }
    back.state = op.state;
    records[0].sum.argmax = 1;
    REQUIRE(t::run_host(back, 2, metrics) == Status::malformed);
    REQUIRE(t::run_host(WarpSoftmaxBackward{back, 4}, 8, metrics) == Status::malformed);
    scale[0] = 3;
    REQUIRE(t::run_host(back, 2, metrics) == Status::wrong_order);
    scale[0] = 0;
    REQUIRE(t::run_host(op, 2, metrics) == Status::invalid_argument);
    op.output = raw.output();
    REQUIRE(op.check() == Status::overlap);
    back.d_bias = back.d_input;
    REQUIRE(back.check() == Status::overlap);
  }
};

void wide_rows() {
  size_t width = 2037;
  Pitched source({2,width,cols,{q::Format::f32}});
  std::vector<float> values(width * 2, 0x1p100f);
  values[width] = 0;
  values[width + 1] = 0x1p110f;
  source.fill(values);
  Pitched y({2,width,rows,{q::Format::f32}});
  std::vector<SoftmaxRecord> records(2);
  Softmax op;
  op.logits.input = source.tensor();
  op.output = y.output();
  op.state = location(records);
  op.representation = Representation::logarithm;
  Metrics metrics;
  REQUIRE(t::run_host(op, 2, metrics) == Status::ok);
  auto expected = y.packed().values();
  REQUIRE(records[0].sum.argmax == 0 && records[1].sum.argmax == 1);
  for (size_t col = 0; col < width; ++col) {
    NEAR(expected[col], -std::log(double(width)), 1e-6, 1e-6);
    NEAR(expected[width + col], double(values[width + col]) - values[width + 1], 0, 0);
  }
  for (uint32_t lanes : {2u, 8u, 32u}) {
    WarpSoftmax block{op, lanes};
    REQUIRE(t::run_host(block, lanes, metrics) == Status::ok);
    y.expect(expected);
    REQUIRE(t::run_host(block, lanes + 1, metrics) == Status::invalid_shape);
  }
  REQUIRE(t::run_host(WarpSoftmax{op, 3}, 3, metrics) == Status::invalid_argument);
  op.logits.scale = 0x1p100f;
  REQUIRE(t::run_host(op, 1, metrics) == Status::overflow);
  op.representation = Representation::probability;
  REQUIRE(t::run_host(op, 1, metrics) == Status::ok);
  REQUIRE(y.packed().values()[width + 1] == 1);
  op.logits.cap = std::numeric_limits<float>::infinity();
  REQUIRE(op.check() == Status::nonfinite);
}

void distant_score(Representation representation) {
  constexpr size_t width = 69;
  constexpr float incoming = 1e20f;
  const q::Shape geometry{1, width, rows, {q::Format::f32}};
  Pitched x(geometry), dy(geometry), y(geometry), dx(geometry), db(geometry);
  std::vector<SoftmaxRecord> state(1);
  std::vector<float> biases(width);
  Softmax op;
  op.logits.input = x.tensor();
  op.logits.column_bias = location(biases);
  op.output = y.output();
  op.state = location(state);
  op.representation = representation;
  SoftmaxBackward gradient{op.logits, dy.tensor(), dx.output(), db.output(), op.state, representation};
  Metrics metrics;
  for (size_t pivot : {0u, 34u, 68u}) {
    size_t rare = (pivot + 37) % width;
    std::vector<float> values(width, -300);
    std::vector<float> upstream(width);
    values[pivot] = 0;
    values[rare] = -40;
    upstream[pivot] = incoming;
    x.fill(values);
    dy.fill(upstream);
    const double tail = std::exp(-40.);
    const double magnitude = incoming * tail / (1 + tail)
                           / (representation == Representation::probability ? 1 + tail : 1);
    for (uint32_t lanes : {1u, 2u, 8u, 32u}) {
      REQUIRE(t::run_host(WarpSoftmax{op, lanes}, lanes, metrics) == Status::ok);
      if (representation == Representation::logarithm) {
        NEAR(y.packed().values()[pivot], -std::log1p(tail), 0, 1e-6);
      }
      for (bool saved : {false, true}) {
        gradient.state = saved ? op.state : Buffer{};
        REQUIRE(t::run_host(gradient, 5, metrics) == Status::ok);
        auto actual = dx.packed().values();
        NEAR(actual[pivot], magnitude, 0, 1e-6);
        NEAR(actual[rare], -magnitude, 0, 1e-6);
        db.expect(actual);
        REQUIRE(t::run_host(WarpSoftmaxBackward{gradient, lanes}, lanes * 2, metrics) == Status::ok);
        for (auto* result : {&dx, &db}) {
          auto values = result->packed().values();
          NEAR(values[pivot], magnitude, 0, 1e-6);
          NEAR(values[rare], -magnitude, 0, 1e-6);
        }
      }
    }
  }
}

void tied_logarithms() {
  const q::Shape dimensions{2, 3, rows, {q::Format::f32}};
  Pitched x(dimensions), dy(dimensions), dx(dimensions), y(dimensions);
  x.fill({0, 0, -40, -1.e-18f, 0, -300});
  dy.fill({1.e20f, 1.e20f, 0, 1.e20f, 1.e20f, 0});
  std::vector<SoftmaxRecord> records(2);
  Softmax forward;
  forward.logits.input = x.tensor();
  forward.output = y.output();
  forward.state = location(records);
  forward.representation = Representation::logarithm;
  Metrics metrics;
  REQUIRE(t::run_host(forward, 2, metrics) == Status::ok);
  SoftmaxBackward back{forward.logits, dy.tensor(), dx.output(), {}, {}, Representation::logarithm};
  float rare = 1.e20f * std::exp(-40.);
  float close = -.5 * 1.e20f * std::expm1(-double(1.e-18f));
  std::vector<float> expected{.5f * rare, .5f * rare, -rare, close, -close, 0};
  for (bool saved : {false, true}) {
    back.state = saved ? forward.state : Buffer{};
    REQUIRE(t::run_host(back, 3, metrics) == Status::ok);
    dx.expect(expected, 1e-7, 1e-6);
    REQUIRE(t::run_host(WarpSoftmaxBackward{back, 4}, 4, metrics) == Status::ok);
    dx.expect(expected, 1e-7, 1e-6);
  }
}

void formats_and_tails() {
  for (auto spec : formats) {
    size_t width = 75;
    Pitched x({1,width,rows,spec});
    Pitched y({1,width,rows,{q::Format::e3m2,q::Scaling::mx}});
    auto values = x.fill(signal(width, 17));
    std::vector<float> p;
    double mass = 0;
    for (double value : values) {
      mass += std::exp(value);
    }
    for (double value : values) {
      p.push_back(std::exp(value) / mass);
    }
    Encoded reference(y.shape);
    reference.fill(p);
    Softmax op;
    op.logits.input = x.tensor();
    op.output = y.output();
    Metrics metrics;
    REQUIRE(t::run_host(WarpSoftmax{op, 8}, 8, metrics) == Status::ok);
    REQUIRE(metrics.elements == width);
    auto actual = y.packed();
    REQUIRE(actual.data == reference.data && actual.scales == reference.scales);
  }
}

} // namespace

int main() {
  for (auto kind : {Representation::probability, Representation::logarithm}) {
    distant_score(kind);
    Sample().verify(kind, 0);
    Sample().verify(kind, 5);
  }
  tied_logarithms();
  wide_rows();
  formats_and_tails();
  return check::done("masked softmax and gradients");
}
