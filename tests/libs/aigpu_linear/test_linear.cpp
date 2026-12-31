// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/warp_vector.hpp"
#include "tensor_fixture.hpp"

#include <array>
#include <cfloat>
#include <numeric>
#include <type_traits>
#include <utility>

using namespace tensor_fixture;
using namespace aigpu::blas::linear;

namespace {

constexpr Layout rows = Layout::row_major;
constexpr Layout cols = Layout::column_major;

size_t offset(Layout layout, size_t n, size_t line, size_t lane) {
  return layout == rows ? line * n + lane : lane * n + line;
}

class Pruned {
public:
  Pitched packed;
  size_t width;
  size_t pitch;
  std::vector<uint8_t> masks;
  std::vector<Discarded> loss;

  explicit Pruned(q::Shape shape)
      : packed(compact(shape))
      , width(shape.width())
      , pitch(ceil_div(width, 8) + 2)
      , masks(pitch * shape.lines(), Pitched::guard)
      , loss(shape.lines()) {}

  Operand operand() {
    return {packed.output(), location(masks), pitch, static_cast<uint32_t>(width)};
  }

  std::vector<float> fill(Pitched& original) {
    Compress operation{original.tensor(), operand(), location(loss), Selection::largest};
    Metrics stats;
    REQUIRE(t::run_host(operation, 7, stats) == Status::ok);
    REQUIRE(stats.elements == packed.shape.rows * packed.shape.cols);
    const auto shape = packed.shape;
    size_t m = original.shape.rows;
    size_t n = original.shape.cols;
    std::vector<float> retained(shape.rows * shape.cols);
    std::vector<size_t> positions(retained.size(), SIZE_MAX);
    auto dense = original.packed().values();
    size_t removed = 0;
    size_t kept = 0;
    double error = 0;
    for (size_t line = 0; line < shape.lines(); ++line) {
      for (size_t k = 0; k < width; k += 4) {
        std::array<float, 4> group{};
        for (size_t j = 0; j < 4 && k + j < width; ++j) {
          group[j] = dense[offset(shape.layout, n, line, k + j)];
        }
        std::array<size_t, 4> order{0, 1, 2, 3};
        std::stable_sort(order.begin(), order.end(), [&](size_t a, size_t b) {
          return std::abs(group[a]) > std::abs(group[b]);
        });
        std::sort(order.begin(), order.begin() + 2);
        uint8_t mask = (masks[line * pitch + k / 8] >> (k % 8)) & 15;
        REQUIRE(mask == ((1u << order[0]) | (1u << order[1])));
        for (size_t j = 0; j < 2; ++j) {
          size_t index = offset(shape.layout, shape.cols, line, k / 2 + j);
          retained[index] = group[order[j]];
          kept += retained[index] != 0;
          if (k + order[j] < width) {
            positions[index] = offset(shape.layout, n, line, k + order[j]);
          }
          float lost = group[order[j + 2]];
          removed += lost != 0;
          error += static_cast<double>(lost) * lost;
        }
      }
      for (size_t byte = ceil_div(width, 8); byte < pitch; ++byte) {
        REQUIRE(masks[line * pitch + byte] == Pitched::guard);
      }
    }
    Discarded total;
    REQUIRE(operation.summarize({loss.data(), loss.size()}, total) == Status::ok);
    REQUIRE(total.removed == removed && total.retained == kept && total.squared == error);
    Encoded expected(shape);
    expected.fill(retained);
    auto observed = packed.packed();
    REQUIRE(observed.data == expected.data && observed.scales == expected.scales);
    auto decoded = expected.values();
    std::vector<float> reconstructed(m * n);
    for (size_t i = 0; i < decoded.size(); ++i) {
      if (positions[i] != SIZE_MAX) {
        reconstructed[positions[i]] = decoded[i];
      }
    }
    return reconstructed;
  }

private:
  static q::Shape compact(q::Shape shape) {
    size_t length = ceil_div(shape.width(), 4) * 2;
    if (shape.layout == rows) {
      shape.cols = length;
    } else {
      shape.rows = length;
    }
    return shape;
  }
};

void masks_and_tails() {
  for (size_t m : {1, 3, 7, 32, 33, 64, 65, 101}) {
    for (Layout layout : {rows, cols}) {
      size_t n = 3;
      size_t h = layout == rows ? n : m;
      size_t w = layout == rows ? m : n;
      Pitched source({h, w, layout == rows ? cols : rows, {q::Format::f32}});
      auto original = signal(m * n, static_cast<unsigned>(m));
      source.fill(original);
      for (auto spec : formats) {
        Pruned compact({h, w, layout, spec});
        auto expected = compact.fill(source);
        Operand operand = compact.operand();
        OperandReader reader;
        REQUIRE(OperandReader::open(operand, reader) == Status::ok);
        REQUIRE(reader.validate() == Status::ok);
        for (size_t line = 0; line < n; ++line) {
          Operand slice;
          REQUIRE(operand.lines_view(line, 1, slice) == Status::ok);
          OperandReader single;
          REQUIRE(OperandReader::open(slice, single) == Status::ok);
          for (size_t i = 0; i < m; ++i) {
            float value;
            REQUIRE(single.read(layout == rows ? 0 : i, layout == rows ? i : 0,
                                value) == Status::ok);
            REQUIRE(value == expected[offset(layout, w, line, i)]);
          }
        }
        Pitched restored({h, w, source.shape.layout, {q::Format::f32}});
        Metrics metrics;
        REQUIRE(t::run_host(Expand{operand, restored.output()}, 5, metrics) == Status::ok);
        restored.expect(expected);
        auto transposed = operand.transpose();
        REQUIRE(t::run_host(Expand{transposed, restored.output().transpose()}, 3,
                            metrics) == Status::ok);
        restored.expect(expected);
        compact.masks[0] &= 0xf0;
        REQUIRE(reader.validate() == Status::malformed);
      }
    }
  }
}

std::vector<float> multiply(size_t m, size_t n, size_t k,
                            const std::vector<float>& a, const std::vector<float>& b) {
  std::vector<float> answer(m * n);
  for (size_t i = 0; i < m; ++i) {
    for (size_t j = 0; j < n; ++j) {
      double acc = 0;
      for (size_t depth = 0; depth < k; ++depth) {
        acc += static_cast<double>(a[i * k + depth]) * b[depth * n + j];
      }
      answer[i * n + j] = static_cast<float>(acc);
    }
  }
  return answer;
}

void products() {
  constexpr size_t count = std::size(formats);
  for (size_t test = 0; test < count * 8; ++test) {
    size_t m = test % 3 == 0 ? 33 : 3;
    size_t n = test % 3 == 1 ? 35 : 2;
    size_t k = (test * 23) % 71 + 1;
    Layout left = test & 1 ? rows : cols;
    Layout right = test & 2 ? rows : cols;
    Layout output = test & 4 ? rows : cols;
    Pitched a({m, k, left, formats[test % count]});
    Pitched b({k, n, right, formats[(test * 7) % count]});
    auto x = a.fill(signal(m * k, test + 17));
    auto y = b.fill(signal(k * n, test + 32));
    Pruned sparse_a({m, k, left, formats[(test + 4) % count]});
    Pruned sparse_b({k, n, right, formats[(test + 11) % count]});
    Product operation;
    if (test % 4 == 0 || test % 4 == 3) {
      x = sparse_a.fill(a);
      operation.left = sparse_a.operand();
    } else {
      operation.left = Operand::dense(a.tensor());
    }
    if (test % 5 >= 3) {
      y = sparse_b.fill(b);
      operation.right = sparse_b.operand();
    } else {
      operation.right = Operand::dense(b.tensor());
    }
    Pitched result({m, n, output, formats[(test * 3) % count]});
    Pitched saved({m, n, output, {q::Format::f32}});
    operation.output = result.output();
    operation.saved = saved.output();
    operation.epilogue.alpha = -0.5;
    operation.epilogue.function = aigpu::dnn::Function::clamp(-128, 64);
    auto reference = multiply(m, n, k, x, y);
    for (auto mode : {Arithmetic::fused, Arithmetic::wide, Arithmetic::compensated}) {
      operation.mode = mode;
      Metrics metrics;
      REQUIRE(t::run_host(operation, 9, metrics) == Status::ok);
      REQUIRE(metrics.elements == 2 * m * n);
      auto expected = saved.packed().values();
      for (size_t i = 0; i < expected.size(); ++i) {
        NEAR(expected[i], reference[i], 0.0005, 0.000004);
        expected[i] = std::clamp(expected[i] * -0.5f, -128.0f, 64.0f);
      }
      Encoded oracle(result.shape);
      oracle.fill(expected);
      auto observed = result.packed();
      REQUIRE(observed.data == oracle.data && observed.scales == oracle.scales);
    }
  }
}

template <typename Left, typename Right, typename = void>
struct CanBind : std::false_type {};

template <typename Left, typename Right>
struct CanBind<Left, Right, std::void_t<decltype(std::declval<VectorDot&>().open(
    std::declval<Left>(), std::declval<Right>(), rows))>> : std::true_type {};

static_assert(CanBind<const Operand&, const Operand&>::value);
static_assert(!CanBind<Operand, const Operand&>::value);
static_assert(!CanBind<const Operand&, Operand>::value);
static_assert(!CanBind<Operand, Operand>::value);

void vector_trees() {
  for (uint32_t lanes : {1, 2, 4, 8, 16, 32}) {
    size_t k = 4 * lanes + 3;
    Pitched a({7, k, rows, {q::Format::f16}});
    Pitched b({k, 1, rows, {q::Format::bf16}});
    Pruned sparse({7, k, rows, {q::Format::e3m2, q::Scaling::mx}});
    a.fill(signal(7 * k, lanes * 5));
    auto x = sparse.fill(a);
    auto y = b.fill(signal(k));
    Pitched output({7, 1, rows, {q::Format::f32}});
    auto reference = multiply(7, 1, k, x, y);
    WarpVector op;
    op.product.left = sparse.operand();
    op.product.right = Operand::dense(b.tensor());
    op.product.output = output.output();
    op.lanes = lanes;
    VectorDot dot;
    REQUIRE(dot.open(op.product.left, op.product.right, static_cast<Layout>(23))
            == Status::invalid_layout);
    Metrics metrics;
    REQUIRE(t::run_host(op, 3 * lanes, metrics) == Status::ok);
    output.expect(reference, 1e-4, 1e-6);
    if (lanes > 1) {
      REQUIRE(t::run_host(op, 1, metrics) == Status::invalid_shape);
    }
    VectorLaunch launch;
    launch.args.dispatch = {{0x2000, 128}, 1, lanes == 2 ? 1u : 2u};
    launch.args.operation = op;
    REQUIRE(launch.check() == Status::invalid_shape);
    launch.args.dispatch.lanes = lanes;
    REQUIRE(launch.check() == Status::ok);
    op.product.mode = Arithmetic::wide;
    REQUIRE(op.check() == Status::unsupported);
  }
}

void adversarial() {
  std::vector<float> original{1.0e12f, 1, -1.0e12f, 0};
  std::vector<float> ones(4, 1);
  Pitched x({1, 4, rows, {q::Format::f32}});
  Pitched y({4, 1, cols, {q::Format::f32}});
  Pitched out({1, 1, rows, {q::Format::f32}});
  x.fill(original);
  y.fill(ones);
  Product product;
  product.left = Operand::dense(x.tensor());
  product.right = Operand::dense(y.tensor());
  product.output = out.output();
  Metrics metrics;
  REQUIRE(t::run_host(product, 1, metrics) == Status::ok);
  out.expect({0});
  for (auto mode : {Arithmetic::compensated, Arithmetic::wide}) {
    product.mode = mode;
    REQUIRE(t::run_host(product, 1, metrics) == Status::ok);
    out.expect({1});
  }
  Pruned compact(x.shape);
  Compress exact{x.tensor(), compact.operand(), location(compact.loss)};
  REQUIRE(t::run_host(exact, 1, metrics) == Status::rejected);
  x.fill({0, 1, -2, 0});
  REQUIRE(t::run_host(exact, 1, metrics) == Status::ok);
  REQUIRE(compact.masks[0] == 6);
  compact.loss[0].removed = 1;
  Discarded total;
  REQUIRE(exact.summarize({compact.loss.data(), 1}, total) == Status::malformed);
  product.saved = product.output;
  REQUIRE(product.check() == Status::overlap);
  product.saved = {};
  product.output.data = product.left.values.data;
  REQUIRE(product.check() == Status::overlap);
  product.output = out.output();
  product.mode = Arithmetic::fused;
  x.fill({FLT_MAX, FLT_MAX, 0, 0});
  REQUIRE(t::run_host(product, 1, metrics) == Status::overflow);
  product.mode = static_cast<Arithmetic>(99);
  REQUIRE(product.check() == Status::unsupported);
  Pitched residual({1, 2, rows, {q::Format::f16}});
  residual.fill({1, 2});
  auto masks = std::vector<uint8_t>{3};
  Operand tail{residual.tensor(), location(masks), 1, 1};
  OperandReader reader;
  REQUIRE(OperandReader::open(tail, reader) == Status::ok);
  REQUIRE(reader.validate() == Status::malformed);
  residual.fill({1, 0});
  REQUIRE(reader.validate() == Status::ok);
  masks[0] = 0x13;
  REQUIRE(reader.validate() == Status::malformed);
  tail.selectors = tail.values.data;
  REQUIRE(tail.check() == Status::overlap);
}

} // namespace

int main() {
  masks_and_tails();
  products();
  vector_trees();
  adversarial();
  return check::done("mixed and structured linear algebra");
}
