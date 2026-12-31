// SPDX-License-Identifier: Apache-2.0

#include "reference.hpp"

using namespace reference;

static void flatten() {
  for (auto order : {Order::token_major, Order::head_major}) {
    Geometry grid{2, 7, 5, 6, 2, 3, 9, order};
    REQUIRE(grid.check() == Status::ok);
    std::vector<Sequence> spans{{6, 4, 13, 8}, {0, 3, 9, 15}};
    Batch batch{grid, location(spans)};
    REQUIRE(batch.check() == Status::ok);
    REQUIRE(grid.group_size() == 3);
    for (size_t i = 0; i < 84; ++i) {
      Query query;
      REQUIRE(batch.query(i, query) == Status::ok);
      REQUIRE(grid.query_row(query.index) == i);
      REQUIRE(query.index.batch == i / 42);
      REQUIRE(query.index.head == (order == Order::token_major ? i % 6 : i / 7 % 6));
      REQUIRE(query.index.token == (order == Order::token_major ? i / 6 % 7 : i % 7));
      REQUIRE(query.active() == (i < 42 && query.index.token < 6));
      REQUIRE(query.kv_head == query.index.head / 3);
      if (query.active()) {
        REQUIRE(query.position == query.index.token + 13);
        REQUIRE(query.offset(2) == -3 - int64_t(query.index.token));
      }
      for (size_t k = 0; k < 5; ++k) {
        size_t expected = order == Order::token_major ? k * 2 + query.kv_head : query.kv_head * 5 + k;
        REQUIRE(query.kv_row(grid, k) == query.index.batch * 10 + expected);
      }
    }
    for (size_t i = 0; i < 20; ++i) {
      auto index = grid.kv(i);
      REQUIRE(index.batch == i / 10);
      REQUIRE(grid.kv_row(index) == i);
    }
    Query query;
    REQUIRE(batch.query(84, query) == Status::invalid_argument);
    spans[0].queries = 8;
    REQUIRE(batch.query(0, query) == Status::invalid_shape);
    spans[0] = {2, 0, UINT32_MAX};
    REQUIRE(batch.query(0, query) == Status::overflow);
    REQUIRE(Sequence{1, 1, UINT32_MAX, UINT32_MAX}.check(grid) == Status::ok);
    batch.limits = {};
    REQUIRE(batch.query(83, query) == Status::ok && query.active());
    REQUIRE(query.position == 6 && query.sequence.keys == 5);
    grid.kv_heads = 4;
    REQUIRE(grid.check() == Status::invalid_shape);
  }
  REQUIRE(Geometry{1, UINT32_MAX, 1, 2, 1, 1, 1}.check() == Status::overflow);
  REQUIRE(Geometry{5, 1, UINT32_MAX, 1, 1, 1, 1}.check() == Status::overflow);
  REQUIRE(Geometry{1, 1, 1, 1, 1, 1, 1, Order(2)}.check() == Status::invalid_layout);
}

static void windows() {
  Geometry grid{1, 3, 6, 1, 1, 1, 1};
  std::vector<Sequence> records{{2, 5}};
  Batch batch{grid, location(records)};
  for (auto q0 : {0u, 1u, 6u, UINT32_MAX - 3}) {
    for (auto k0 : {0u, 3u, 7u, UINT32_MAX - 5}) {
      records[0] = {2, 5, q0, k0};
      for (auto left : {0u, 2u, UINT32_MAX}) {
        for (auto right : {0u, 1u, UINT32_MAX}) {
          for (auto sinks : {0u, 2u, 6u}) {
            Mask mask{{left, right, sinks}, {}, {}};
            REQUIRE(mask.check(grid) == Status::ok);
            for (size_t row = 0; row < 3; ++row) {
              Query query;
              REQUIRE(batch.query(row, query) == Status::ok);
              Visibility view;
              REQUIRE(mask.select(grid, query, view) == Status::ok);
              std::vector<size_t> expected, actual;
              for (size_t k = 0; k < 6; ++k) {
                int64_t distance = int64_t(k0) + int64_t(k) - q0 - int64_t(row);
                bool visible = row < 2 && k < 5 && distance <= right
                            && (distance >= -int64_t(left) || k < sinks);
                REQUIRE(visible == view.includes(k));
                if (visible) {
                  expected.push_back(k);
                }
              }
              REQUIRE(view.visit({0, 6}, [&](size_t k) {
                actual.push_back(k);
                return Status::ok;
              }) == Status::ok);
              REQUIRE(expected == actual);
              if (!expected.empty()) {
                REQUIRE(view.visit({0, 6}, [](size_t) { return Status::rejected; })
                        == Status::rejected);
              }
            }
          }
        }
      }
    }
  }
  REQUIRE(Window::causal(3, 7).check(grid) == Status::invalid_argument);
}

static void sparse() {
  Geometry grid{2, 5, 23, 4, 1, 4, 2, Order::head_major};
  std::vector<uint8_t> flags(grid.query_rows() * grid.keys);
  for (size_t i = 0; i < flags.size(); ++i) {
    flags[i] = (i % 3 != 0);
  }
  auto bits = bitmap(flags, grid.keys);
  std::vector<aigpu::dnn::Segment> rows(grid.query_rows(), {1, 21});
  Batch batch{grid, {}};
  for (auto scope : {BlockScope::shared, BlockScope::batch, BlockScope::head,
                     BlockScope::batch_head}) {
    std::vector<uint32_t> offsets{0};
    std::vector<uint32_t> columns;
    size_t planes = (scope == BlockScope::batch || scope == BlockScope::batch_head ? 2 : 1)
                  * (scope == BlockScope::head || scope == BlockScope::batch_head ? 4 : 1);
    for (size_t i = 0; i < planes * 3; ++i) {
      for (size_t j = 0; j < 6; ++j) {
        if ((i + j) % 3 != 2) {
          columns.push_back(j);
        }
      }
      offsets.push_back(columns.size());
    }
    BlockPattern pattern{location(offsets), location(columns), 2, 4, uint32_t(columns.size()), scope};
    Mask mask{{}, pattern, {location(rows), location(bits), 3}};
    REQUIRE(mask.check(grid) == Status::ok && pattern.validate(grid) == Status::ok);
    for (size_t r = 0; r < grid.query_rows(); ++r) {
      Query query;
      REQUIRE(batch.query(r, query) == Status::ok);
      Visibility view;
      REQUIRE(mask.select(grid, query, view) == Status::ok);
      size_t table = (scope == BlockScope::batch ? query.index.batch
                    : scope == BlockScope::head ? query.index.head
                    : scope == BlockScope::batch_head ? r / 5 : 0);
      size_t index = table * 3 + query.index.token / 2;
      for (size_t lower = 0; lower < 24; ++lower) {
        std::vector<size_t> expected, actual;
        size_t upper = std::min(lower + 11, size_t(23));
        for (size_t k = lower; k < upper; ++k) {
          bool allowed = k && k < 22 && flags[r * 23 + k] && (index + k / 4) % 3 != 2;
          REQUIRE(allowed == view.includes(k));
          if (allowed) {
            expected.push_back(k);
          }
        }
        REQUIRE(view.visit({lower, upper}, [&](size_t k) {
          actual.push_back(k);
          return Status::ok;
        }) == Status::ok);
        REQUIRE(expected == actual);
      }
    }
    offsets[0] = 1;
    REQUIRE(pattern.validate(grid) == Status::malformed);
    offsets[0] = 0;
    offsets.back()--;
    REQUIRE(pattern.validate(grid) == Status::malformed);
    offsets.back()++;
    columns[1] = columns.front();
    REQUIRE(pattern.validate(grid) == Status::malformed);
    columns[1] = UINT32_MAX;
    REQUIRE(pattern.validate(grid) == Status::malformed);
    pattern.columns = pattern.offsets;
    pattern.entries = offsets.size();
    REQUIRE(pattern.check(grid) == Status::overlap);
    std::fill(offsets.begin(), offsets.end(), 0);
    pattern.columns = {};
    pattern.entries = 0;
    REQUIRE(pattern.validate(grid) == Status::ok);
    SparseRow empty;
    REQUIRE(pattern.select(grid, {0, 0, 0}, empty) == Status::ok);
    REQUIRE(!empty.contains(0));
  }
}

int main() {
  flatten();
  windows();
  sparse();
  return check::done("attention geometry");
}
