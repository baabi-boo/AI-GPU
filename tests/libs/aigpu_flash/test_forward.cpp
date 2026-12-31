// SPDX-License-Identifier: Apache-2.0
#include "reference_host.hpp"

using namespace reference;

static void validate(Data& data, Attention attention, const Result& truth, uint32_t parts) {
  Host host{11};
  auto tmp = data.split(parts);
  REQUIRE(attention.input.rules.validate() == Status::ok);
  auto report = forward(host, attention);
  REQUIRE(report.success() && report.launches == 1);
  REQUIRE(report.metrics.elements == truth.output.size());
  data.output.expect(truth.output, 3e-6, 3e-6);
  for (size_t i = 0; i < data.q_rows; ++i) {
    auto& norm = data.state[i].weights;
    auto begin = truth.weights.begin() + i * data.shape.keys;
    auto end = begin + data.shape.keys;
    auto pos = std::max_element(begin, end);
    REQUIRE(norm.count == std::count_if(begin, end, [](double p) { return p > 0; }));
    if (norm.count) {
      REQUIRE(norm.argmax == size_t(pos - begin));
      NEAR(norm.mass() * *pos, 1, 1e-12, 1e-12);
    }
  }
  std::vector<Record> saved = data.state;
  report = forward(host, attention, &tmp);
  REQUIRE(report.success() && report.launches == 2);
  REQUIRE(report.metrics.elements == truth.output.size());
  data.output.expect(truth.output, 3e-6, 3e-6);
  for (size_t i = 0; i < data.q_rows; ++i) {
    auto& norm = data.state[i].weights;
    auto& expected = saved[i].weights;
    REQUIRE(norm.count == expected.count && norm.argmax == expected.argmax);
    NEAR(norm.maximum, expected.maximum, 0, 0);
    NEAR(norm.tail, expected.tail, 2e-14, 2e-14);
    NEAR(norm.gap, expected.gap, 2e-14, 2e-14);
  }
  Pitched inspected(matrix(data.q_rows, 1, Layout::column_major));
  Inspect operation{attention.input.rules, attention.state, inspected.output()};
  Metrics stats;
  for (auto stat : {Statistic::log_partition, Statistic::entropy, Statistic::peak,
                    Statistic::peak_probability}) {
    operation.statistic = stat;
    REQUIRE(host.run(operation, stats) == Status::ok);
    REQUIRE(stats.elements == data.q_rows);
    inspected.expect(stat == Statistic::log_partition ? truth.log_partition
                   : stat == Statistic::entropy ? truth.entropy
                   : stat == Statistic::peak ? truth.peak : truth.probability, 1e-6, 1e-6);
  }
  ++operation.rules.generation;
  REQUIRE(host.run(operation, stats) == Status::wrong_order);
}

static void ragged() {
  for (auto layout : {Order::head_major, Order::token_major}) {
    for (uint32_t kv : {1, 2, 4}) {
      Geometry grid{3, 4, 11, 4, kv, 9, 35, layout};
      Data data(grid, BiasScope::head, formats[2], formats[3], formats[11]);
      data.bounds = {{4, 11, 8, 2}, {3, 6, 2, 0}, {2, 0, 4, 11}};
      data.angles(1, 8, 13, Pairing::split_half);
      data.dropout = 1.6f;
      for (size_t i = 0; i < data.kept.size(); ++i) {
        data.eligible[i] = (i % 7 != 2);
        data.kept[i] = (i % 3 != 1);
      }
      Attention attention = data.prepare();
      data.combined(attention.input.rules);
      Result truth = data.compute();
      validate(data, attention, truth, 7);
      REQUIRE(std::count_if(truth.entropy.begin(), truth.entropy.end(),
                            [](float h) { return h > 0; }) > 5);
    }
  }
}

static void precision() {
  constexpr size_t count = sizeof(formats) / sizeof(*formats);
  for (size_t i = 0; i < count; ++i) {
    Geometry grid{1, 2, 7, 2, 1, 5, 39};
    Data data(grid, BiasScope::shared, formats[i], formats[(i + 4) % count],
              formats[(i + 8) % count], formats[i]);
    data.cap = 0;
    auto attention = data.prepare(false);
    attention.state = {};
    attention.input.rules.dropout = {};
    auto truth = data.compute();
    Encoded expected(data.output.shape);
    auto expected_stats = expected.fill(truth.output);
    auto split = data.split(7);
    Host host{9};
    auto report = forward(host, attention, &split);
    REQUIRE(report.success());
    REQUIRE(report.metrics.conversion.clipped == expected_stats.clipped);
    auto actual = data.output.packed();
    REQUIRE(actual.data == expected.data && actual.scales == expected.scales);
    auto split_data = data.output.data;
    Host single{1};
    REQUIRE(forward(single, attention, &split).success());
    REQUIRE(data.output.data == split_data);
    REQUIRE(forward(single, attention).success());
    REQUIRE(data.output.data == split_data);
  }
}

static void peaked() {
  Normalizer row;
  Blend weights;
  REQUIRE(row.push(0, -40, weights) == Status::ok);
  REQUIRE(row.push(1, 0, weights) == Status::ok);
  NEAR(row.tail, std::exp(-40.), 0, 1e-14);
  NEAR(row.log_partition(), std::exp(-40.), 0, 1e-14);
  NEAR(row.entropy(), 41 * std::exp(-40.), 0, 1e-14);
  NEAR(row.log_probability(0), -std::exp(-40.), 0, 1e-14);
  Normalizer extra;
  REQUIRE(extra.push(2, 0, weights) == Status::ok);
  REQUIRE(extra.merge(row, weights) == Status::ok);
  REQUIRE(extra.argmax == 1 && extra.count == 3);
  NEAR(extra.mass(), 2, 1e-15, 0);
  REQUIRE(extra.push(0, INFINITY, weights) == Status::overflow);
  extra.tail = NAN;
  REQUIRE(row.merge(extra, weights) == Status::malformed);
  Accumulator accumulator;
  std::vector<double> invalid{1};
  REQUIRE(accumulator.merge({}, {invalid.data(), 1}) == Status::malformed);
  accumulator.clear();
  float out = NAN;
  REQUIRE(accumulator.normalize(1, &out) == Status::ok && out == 0);
}

static void malformed() {
  Geometry grid{1, 2, 4, 2, 1, 3, 3};
  Data data(grid);
  Attention operation = data.prepare();
  Attention changed = operation;
  changed.output = data.queries.output().transpose();
  REQUIRE(changed.check() == Status::invalid_shape);
  changed = operation;
  changed.input.queries = data.output.tensor();
  REQUIRE(changed.check() == Status::overlap);
  changed = operation;
  changed.input.rules.dropout.multiplier = INFINITY;
  REQUIRE(changed.check() == Status::nonfinite);
  changed.input.rules.dropout = {{}, 2};
  REQUIRE(changed.check() == Status::invalid_argument);
  data.slopes.back() = NAN;
  REQUIRE(operation.input.rules.validate() == Status::nonfinite);
  data.slopes.back() = 0;
  data.temperatures.back() = 0;
  REQUIRE(operation.input.rules.validate() == Status::invalid_argument);
  data.temperatures.back() = 1;
  auto partition = data.split(2);
  DensePartial partial;
  Combine combine;
  REQUIRE(decompose(operation, partition, partial, combine) == Status::ok);
  Host host{3};
  Metrics metrics;
  REQUIRE(host.run(combine, metrics) == Status::incomplete);
  REQUIRE(host.run(partial, metrics) == Status::ok);
  auto saved = data.local[0];
  std::swap(data.local[0], data.local[1]);
  REQUIRE(host.run(combine, metrics) == Status::wrong_order);
  data.local[0] = saved;
  data.local[0].weights.argmax = 3;
  REQUIRE(host.run(combine, metrics) == Status::malformed);
  data.local[0] = saved;
  data.numerators[0] = INFINITY;
  REQUIRE(host.run(combine, metrics) == Status::malformed);
  partition.numerators = partition.records;
  auto report = forward(host, operation, &partition);
  REQUIRE(report.status == Status::overlap && report.launches == 0);
  partition.parts = 5;
  REQUIRE(partition.check(grid) == Status::invalid_shape);
  partition.parts = 0;
  REQUIRE(partition.check(grid) == Status::invalid_shape);
  Partitions::Size capacity;
  REQUIRE(Partitions::capacity({1, UINT32_MAX, UINT32_MAX, 1, 1, 1, UINT32_MAX},
                               UINT32_MAX, capacity) == Status::overflow);
}

int main() {
  ragged();
  precision();
  peaked();
  malformed();
  return check::done("online and split attention");
}
