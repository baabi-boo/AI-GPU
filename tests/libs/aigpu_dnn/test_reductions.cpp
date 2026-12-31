// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/reduce.hpp"
#include "tensor_fixture.hpp"

#include <cfloat>
#include <numeric>

using namespace tensor_fixture;
using namespace aigpu::dnn;

namespace {

void compare(const Summary& summary, const std::vector<float>& values,
             const std::vector<size_t>& selected) {
  REQUIRE(summary.moments.count == selected.size());
  REQUIRE(summary.check(0, values.size()) == Status::ok);
  if (selected.empty()) {
    REQUIRE(summary.argmin == UINT32_MAX && summary.argmax == UINT32_MAX);
    return;
  }
  double sum = 0;
  double l1 = 0;
  double squares = 0;
  for (auto index : selected) {
    double value = values[index];
    sum += value;
    l1 += std::abs(value);
    squares += value * value;
  }
  double mean = sum / selected.size();
  double m2 = 0;
  for (auto index : selected) {
    m2 += std::pow(values[index] - mean, 2);
  }
  auto less = [&](size_t l, size_t r) { return values[l] < values[r]; };
  size_t argmin = *std::min_element(selected.begin(), selected.end(), less);
  size_t argmax = *std::max_element(selected.begin(), selected.end(), less);
  REQUIRE(summary.argmin == argmin && summary.argmax == argmax);
  double variance = m2 / selected.size();
  double expected[] = {sum, mean, values[argmin], values[argmax], variance,
                       selected.size() > 1 ? m2 / (selected.size() - 1) : 0,
                       std::sqrt(variance), l1, std::sqrt(squares),
                       std::sqrt(squares / selected.size()), squares};
  for (size_t i = 0; i < std::size(expected); ++i) {
    double value;
    auto kind = static_cast<Reduction>(i);
    if (kind == Reduction::sample_variance && selected.size() < 2) {
      REQUIRE(summary.value(kind, value) == Status::invalid_shape);
    } else {
      REQUIRE(summary.value(kind, value) == Status::ok);
      NEAR(value, expected[i], 1e-10, 2e-12);
    }
  }
}

void masked_rows(size_t width, q::Specification spec) {
  constexpr size_t rows = 4;
  size_t pitch = ceil_div(width, 8) + 3;
  std::vector<uint8_t> bits(rows * pitch);
  std::vector<Segment> segments;
  std::vector<std::vector<size_t>> selected(rows);
  for (size_t row = 0; row < rows; ++row) {
    size_t first = row == 0 ? width : row == 1 ? width - 1 : row == 2 ? width / 3 : 0;
    segments.push_back({static_cast<uint32_t>(first), static_cast<uint32_t>(width - first)});
    for (size_t col = 0; col < width; ++col) {
      if (row != 2 || col % 3) {
        bits[row * pitch + col / 8] |= uint8_t(1u << (col % 8));
        if (col >= first) {
          selected[row].push_back(col);
        }
      }
    }
  }
  Domain domain{location(segments), location(bits), pitch};
  Pitched source({rows, width, Layout::column_major, spec});
  auto values = source.fill(signal(rows * width, static_cast<unsigned>(width)));
  Pitched output({rows, 1, Layout::row_major, {q::Format::f32}});
  std::vector<Summary> totals(rows);
  Reduce reduce{{source.tensor(), domain}, {output.output(), location(totals), Reduction::variance}};
  Metrics stats;
  REQUIRE(t::run_host(reduce, 7, stats) == Status::ok);
  REQUIRE(stats.elements == rows);
  auto expected = output.packed().values();
  for (size_t row = 0; row < rows; ++row) {
    std::vector<float> line(values.begin() + row * width, values.begin() + (row + 1) * width);
    compare(totals[row], line, selected[row]);
    NEAR(expected[row], totals[row].moments.variance(), 1e-6, 1e-6);
  }
  for (size_t tasks : {size_t(1), std::min<size_t>(width, 7), width}) {
    std::vector<Partial> scratch(rows * tasks);
    Partitions parts{location(scratch), rows, static_cast<uint32_t>(width), static_cast<uint32_t>(tasks)};
    size_t bytes = 0;
    REQUIRE(parts.bytes(bytes) == Status::ok && bytes == scratch.size() * sizeof(Partial));
    PartialRows partial{reduce.source, parts};
    CombineRows combine{parts, reduce.output};
    REQUIRE(t::run_host(partial, 17, stats) == Status::ok);
    REQUIRE(!stats.elements);
    REQUIRE(t::run_host(combine, 2, stats) == Status::ok);
    output.expect(expected, 1e-6, 2e-6);
    for (size_t row = 0; row < rows; ++row) {
      std::vector<float> line(values.begin() + row * width, values.begin() + (row + 1) * width);
      compare(totals[row], line, selected[row]);
    }
    scratch.back().row = 0;
    REQUIRE(t::run_host(combine, 5, stats) == Status::wrong_order);
    scratch.back().row = rows - 1;
    scratch.back().summary.moments.count = UINT64_MAX;
    REQUIRE(t::run_host(combine, 5, stats) == Status::malformed);
  }
  segments[0].count = 1;
  REQUIRE(t::run_host(reduce, 1, stats) == Status::malformed);
  segments[0].count = 0;
  if (width % 8) {
    bits[width / 8] |= 0x80;
    REQUIRE(t::run_host(reduce, 1, stats) == Status::malformed);
  }
}

void adversarial() {
  Summary summary;
  summary.add(0, 1e30f);
  summary.add(1, 3);
  summary.add(2, -1e30f);
  REQUIRE(summary.total.value() == 3);
  REQUIRE(summary.argmax == 0 && summary.argmin == 2);
  Summary ties;
  ties.add(7, 42);
  ties.add(4, 42);
  REQUIRE(ties.argmin == 4 && ties.argmax == 4);
  REQUIRE(ties.check(4, 8) == Status::ok);
  ties.argmin = 3;
  REQUIRE(ties.check(4, 8) == Status::malformed);
  Pitched source({1, 2, Layout::row_major, {q::Format::f32}});
  Pitched output({1, 1, Layout::row_major, {q::Format::f32}});
  source.fill({FLT_MAX, FLT_MAX});
  Reduce operation{{source.tensor(), {}}, {output.output(), {}, Reduction::sum}};
  Metrics metrics;
  REQUIRE(t::run_host(operation, 1, metrics) == Status::overflow);
  operation.output.reduction = Reduction::rms;
  REQUIRE(t::run_host(operation, 1, metrics) == Status::ok);
  output.expect({FLT_MAX});
  operation.output.values.data = operation.source.input.data;
  REQUIRE(operation.check() == Status::overlap);
  Partitions enormous{{}, UINT32_MAX, UINT32_MAX, UINT32_MAX};
  size_t bytes;
  REQUIRE(enormous.bytes(bytes) == Status::overflow);
}

} // namespace

int main() {
  for (size_t n : {1, 2, 9, 32, 43, 129}) {
    for (auto spec : formats) {
      masked_rows(n, spec);
    }
  }
  adversarial();
  return check::done("masked reductions");
}
