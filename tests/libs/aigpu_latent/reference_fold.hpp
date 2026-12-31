// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reference.hpp"
#include "aigpu_flash/latent/fold_gradient.hpp"
#include "aigpu_flash/latent/folded_inference.hpp"

namespace latent_test {

/// Explicitly apply the three original matrices without folding.
struct Adapter {
  Example& data;
  l::Basis basis;
  std::vector<float> x;
  std::vector<float> hidden;
  std::vector<float> query;
  std::vector<float> output;
  std::vector<float> da;
  std::vector<float> dy;

  Adapter(Example& example, uint32_t narrow, uint32_t wide)
      : data(example)
      , basis{example.spec, narrow, wide}
      , x(values(basis.tokens() * narrow, 71))
      , hidden(values(example.reference.q_rows * example.spec.rank, 72))
      , query(values(basis.query_rows(false) * narrow, 73))
      , output(values(wide * basis.value_columns(false), 74))
      , da(values(example.reference.q_rows * example.spec.compact().width, 75))
      , dy(values(basis.tokens() * wide, 76)) {}

  std::vector<double> q_rows() const {
    const auto& grid = basis.spec.grid;
    std::vector<double> result(grid.query_rows() * grid.width);
    for (size_t row = 0; row < grid.query_rows(); ++row) {
      auto id = grid.query(row);
      if (id.token >= data.reference.bounds[id.batch].queries) {
        continue;
      }
      size_t token = id.batch * grid.queries + id.token;
      for (size_t c = 0; c < grid.width; ++c) {
        size_t channel = id.head * grid.width + c;
        for (size_t i = 0; i < basis.query_width; ++i) {
          result[row * grid.width + c] += double(x[token * basis.query_width + i])
                                        * query[channel * basis.query_width + i];
        }
      }
    }
    return result;
  }

  std::vector<double> absorb() const {
    const auto& spec = basis.spec;
    const auto& grid = spec.grid;
    auto q = q_rows();
    size_t width = spec.rank + spec.rotary;
    std::vector<double> result(grid.query_rows() * width);
    for (size_t row = 0; row < grid.query_rows(); ++row) {
      size_t group = grid.query(row).head * grid.kv_heads / grid.heads;
      for (size_t c = 0; c < spec.content(); ++c) {
        for (size_t r = 0; r < spec.rank; ++r) {
          size_t i = (group * spec.group_rows() + c) * spec.rank + r;
          result[row * width + r] += q[row * grid.width + c] * data.weights[i];
        }
      }
      for (size_t c = 0; c < spec.rotary; ++c) {
        result[row * width + spec.rank + c] = q[row * grid.width + spec.content() + c];
      }
    }
    return result;
  }

  std::vector<double> project(const std::vector<double>& heads) const {
    const auto& grid = basis.spec.grid;
    std::vector<double> result(basis.tokens() * basis.output_width);
    for (size_t row = 0; row < grid.query_rows(); ++row) {
      auto id = grid.query(row);
      if (id.token >= data.reference.bounds[id.batch].queries) {
        continue;
      }
      size_t token = id.batch * grid.queries + id.token;
      for (size_t o = 0; o < basis.output_width; ++o) {
        for (size_t v = 0; v < grid.values; ++v) {
          size_t w = (o * grid.heads + id.head) * grid.values + v;
          result[token * basis.output_width + o] += output[w] * heads[row * grid.values + v];
        }
      }
    }
    return result;
  }

  std::vector<double> restore() const {
    const auto& spec = basis.spec;
    const auto& grid = spec.grid;
    std::vector<double> full(grid.query_rows() * grid.values);
    for (size_t row = 0; row < grid.query_rows(); ++row) {
      size_t group = grid.query(row).head * grid.kv_heads / grid.heads;
      size_t first = group * spec.group_rows() + spec.content();
      for (size_t v = 0; v < grid.values; ++v) {
        for (size_t rank = 0; rank < spec.rank; ++rank) {
          full[row * grid.values + v] += double(hidden[row * spec.rank + rank])
                                      * data.weights[(first + v) * spec.rank + rank];
        }
      }
    }
    return project(full);
  }

  std::vector<float> decode() {
    auto q = q_rows();
    data.reference.q_data.assign(q.begin(), q.end());
    auto attended = data.compute().output;
    auto result = project({attended.begin(), attended.end()});
    return {result.begin(), result.end()};
  }

  double loss() {
    auto a = absorb();
    auto y = restore();
    return std::inner_product(a.begin(), a.end(), da.begin(), 0.0)
         + std::inner_product(y.begin(), y.end(), dy.begin(), 0.0);
  }

  std::vector<float> gradient(std::vector<float>& variable) {
    std::vector<float> result;
    for (auto& value : variable) {
      constexpr float h = 0x1p-10f;
      float old = value;
      value = old + h;
      double high = loss();
      value = old - h;
      double low = loss();
      value = old;
      result.push_back((high - low) / (2 * h));
    }
    return result;
  }
};

} // namespace latent_test

namespace latent_test {

template <typename Runner, typename Factory>
void check_fold(Runner& runner, Factory create, Example& example, const Rules& rules, l::Cache cache,
                l::Intermediates storage) {
  Adapter adapter(example, 3, 4);
  const auto& spec = example.spec;
  const auto& basis = adapter.basis;
  auto query = create(q::Shape{basis.query_rows(false), 3, rows, {}});
  auto kv = create(q::Shape{spec.projection_rows(), spec.rank, rows, {}});
  auto output = create(q::Shape{4, basis.value_columns(false), Layout::column_major, {}});
  query.fill(adapter.query);
  kv.fill(example.weights);
  output.fill(adapter.output);
  l::Projections original{query.tensor(), kv.tensor(), output.tensor()};
  auto left = create(q::Shape{basis.query_rows(true), 3, Layout::column_major, {}});
  auto right = create(q::Shape{4, basis.value_columns(true), rows, {}});
  l::Folded folded{left.output(), right.output()};
  l::Fold fold{basis, original, folded};
  Metrics metrics;
  REQUIRE(runner.run(fold, metrics) == Status::ok);
  REQUIRE(metrics.elements == folded.elements());

  auto x = create(q::Shape{basis.tokens(), 3, rows, {}});
  auto y = create(q::Shape{basis.tokens(), 4, rows, {}});
  auto h = create(q::Shape{spec.grid.query_rows(), spec.rank, rows, {}});
  auto da = create(q::Shape{spec.grid.query_rows(), spec.compact().width, rows, {}});
  auto dy = create(q::Shape{basis.tokens(), 4, rows, {}});
  auto dx = create(x.tensor().shape());
  auto dh = create(h.tensor().shape());
  x.fill(adapter.x);
  h.fill(adapter.hidden);
  da.fill(adapter.da);
  dy.fill(adapter.dy);
  auto limits = rules.batch.limits;
  l::FoldedMap restore{basis, limits, folded.output, h.tensor(), y.output(), l::Map::restore};
  REQUIRE(runner.run(restore, metrics) == Status::ok);
  auto reference = adapter.restore();
  y.expect({reference.begin(), reference.end()}, 2e-6, 2e-6);
  l::FoldedMap query_adjoint{basis, limits, folded.query, da.tensor(), dx.output(),
                             l::Map::absorb_adjoint};
  l::FoldedMap out_adjoint{basis, limits, folded.output, dy.tensor(), dh.output(),
                           l::Map::restore_adjoint};
  REQUIRE(runner.run(query_adjoint, metrics) == Status::ok);
  REQUIRE(runner.run(out_adjoint, metrics) == Status::ok);
  dx.expect(adapter.gradient(adapter.x), 2e-6, 2e-6);
  dh.expect(adapter.gradient(adapter.hidden), 2e-6, 2e-6);
  auto dleft = create(folded.query.shape());
  auto dright = create(folded.output.shape());
  l::Folded upstream{dleft.output(), dright.output()};
  l::FoldedGradient compose{basis, limits, x.tensor(), h.tensor(), da.tensor(), dy.tensor(), upstream};
  REQUIRE(runner.run(compose, metrics) == Status::ok);
  auto dquery = create(original.query.shape());
  auto dkv = create(original.kv.shape());
  auto dout = create(original.output.shape());
  l::Projections gradients{dquery.output(), dkv.output(), dout.output()};
  l::UnfoldGradient pullback{basis, original, upstream, gradients};
  REQUIRE(runner.run(pullback, metrics) == Status::ok);
  dquery.expect(adapter.gradient(adapter.query), 2e-6, 2e-6);
  dkv.expect(adapter.gradient(example.weights), 2e-6, 2e-6);
  dout.expect(adapter.gradient(adapter.output), 2e-6, 2e-6);
  l::FoldedInput input{basis, rules, x.tensor(), folded, cache};
  l::FoldedInference decode{input, storage, y.output(), {}};
  auto report = decode.run(runner);
  REQUIRE(report.success() && report.launches == 3);
  y.expect(adapter.decode(), 4e-6, 4e-6);
  compose.output.query = da.output();
  REQUIRE(compose.check() != Status::ok);
  pullback.output.kv = kv.output();
  REQUIRE(pullback.check() == Status::overlap);
  decode.output = dy.output();
  decode.output.data = folded.output.data;
  REQUIRE(decode.run(runner).status == Status::overlap);
}

} // namespace latent_test
