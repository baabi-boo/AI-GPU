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
    records[0].sum.mass = 0;
    REQUIRE(t::run_host(back, 1, metrics) == Status::malformed);
    back.state = {};
    REQUIRE(t::run_host(back, 1, metrics) == Status::ok);
    dx.expect(derivative);
    for (uint32_t width : {1u, 2u, 4u, 8u, 16u, 32u}) {
      REQUIRE(t::run_host(WarpSoftmax{op, width}, 3 * width, metrics) == Status::ok);
      y.expect(expected, 1e-7, 1e-6);
    }
    back.state = op.state;
    records[0].sum.argmax = 1;
    REQUIRE(t::run_host(back, 2, metrics) == Status::malformed);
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
    Sample().verify(kind, 0);
    Sample().verify(kind, 5);
  }
  wide_rows();
  formats_and_tails();
  return check::done("masked softmax and gradients");
}
