// SPDX-License-Identifier: Apache-2.0

#include "aigpu_flash/paged/session.hpp"
#include "aigpu_flash/plan.hpp"
#include "aigpu_flash/reference.hpp"

using namespace reference;
namespace p = aigpu::flash::paged;

static void coordinates() {
  for (Order layout : {Order::token_major, Order::head_major}) {
    for (uint32_t width = 1; width <= 9; ++width) {
      p::Pool pool{7, width, 3, layout};
      REQUIRE(pool.check() == Status::ok);
      std::vector<bool> seen(pool.rows());
      for (size_t i = 0; i < pool.slots(); ++i) {
        for (size_t h = 0; h < pool.heads; ++h) {
          size_t r = pool.row(i, h);
          REQUIRE(r < seen.size() && !seen[r]);
          seen[r] = true;
          REQUIRE(pool.slot(r) == i && pool.head(r) == h);
          REQUIRE(r / pool.heads / width == i / width);
        }
      }
      for (uint32_t keys = 1; keys <= 31; ++keys) {
        Geometry grid{1, 1, keys, 3, 3, 1, 1};
        size_t stride = 0;
        for (size_t offset = 0; offset < width; ++offset) {
          size_t expected = (offset + keys + width - 1) / width;
          REQUIRE(pool.blocks(keys, offset) == expected);
          REQUIRE(pool.blocks(0, offset) == 0);
          stride = std::max(expected, stride);
        }
        REQUIRE(pool.stride(grid) == stride);
        p::Table::Size size;
        REQUIRE(p::Table::capacity(grid, pool, stride, false, size) == Status::ok);
        REQUIRE(size.total == 16 * (7 + stride));
      }
    }
  }
  p::Pool pool{UINT32_MAX, 1, 2};
  REQUIRE(pool.check() == Status::overflow);
  pool = {1, 2, 0};
  REQUIRE(pool.check() == Status::invalid_shape);
  pool = {1, 1, 1, static_cast<Order>(11)};
  REQUIRE(pool.check() == Status::invalid_layout);
}

static void table_failures() {
  Geometry grid{2, 1, 4, 1, 1, 1, 1};
  std::vector<Sequence> limits{{1, 3}, {0, 0}};
  Batch batch{grid, location(limits)};
  std::vector<p::Lease> leases{{2, 1}, {7, 1}, {6, 0}};
  std::vector<p::Entry> entries{{2, 0}, {7, 1}, {}, {}};
  std::vector<uint32_t> offsets{1, 0};
  p::Table table{{3, 2, 1}, location(entries), location(leases), location(offsets), 7, 2};
  Metrics stats;
  auto validate = [&] { return t::run_host(p::Validate{batch, table}, 7, stats); };
  REQUIRE(validate() == Status::ok);
  p::Mapping mapping;
  REQUIRE(table.select(0, 3, mapping) == Status::ok);
  size_t slot = UINT32_MAX;
  REQUIRE(mapping.resolve(3, slot) == Status::invalid_argument && slot == UINT32_MAX);
  REQUIRE(mapping.row(0, 1, slot) == Status::invalid_argument);
  REQUIRE(mapping.resolve(2, slot) == Status::ok && slot == 3);
  entries[0].generation = 1;
  REQUIRE(validate() == Status::wrong_order);
  REQUIRE(mapping.resolve(0, slot) == Status::wrong_order && slot == 3);
  entries[0] = {2, 0};
  entries[1] = {6, 2};
  REQUIRE(validate() == Status::incomplete);
  entries[1] = {7, 3};
  REQUIRE(validate() == Status::malformed);
  entries[1] = {7, 1};
  entries[3].page = 1;
  REQUIRE(validate() == Status::malformed);
  entries[3] = {};
  offsets[1] = 1;
  REQUIRE(validate() == Status::malformed);
  offsets[1] = 0;
  offsets[0] = 2;
  REQUIRE(validate() == Status::malformed);
  offsets[0] = 1;
  leases[2].generation = 8;
  REQUIRE(validate() == Status::malformed);
  leases[2] = {};
  table.stride = 1;
  REQUIRE(validate() == Status::insufficient_storage);
  table.stride = 2;
  table.entries.bytes -= 1;
  REQUIRE(validate() == Status::insufficient_storage);
  table.entries = location(entries);
  table.leases = location(entries);
  REQUIRE(validate() == Status::overlap);
  table.leases = location(leases);
  table.offsets = {};
  REQUIRE(validate() == Status::ok);
  table.epoch = 0;
  REQUIRE(validate() == Status::invalid_argument);
}

static void write_failures() {
  p::Pool pool{5, 2, 1};
  std::vector<p::Lease> leases{{5, 2}, {4, 1}, {6, 1}, {6, 1}, {6, 1}};
  std::vector<p::Move> moves{{4, 0, 5}, {5, 0}, {6, 2, 4}, {8, 1}};
  p::Schedule schedule{pool, location(leases), location(moves), 6, 4, 2};
  REQUIRE(schedule.validate() == Status::ok);
  moves[3].source = 2;
  REQUIRE(schedule.validate() == Status::malformed);
  moves[3].source = 1;
  moves[0].generation = 4;
  REQUIRE(schedule.validate() == Status::wrong_order);
  moves[0] = {4, 4, 6};
  REQUIRE(schedule.validate() == Status::malformed);
  moves[0] = {4, 0, 5};
  leases[2].owners = 2;
  REQUIRE(schedule.validate() == Status::overlap);
  leases[2].owners = 1;
  leases[2].generation = 5;
  REQUIRE(schedule.validate() == Status::wrong_order);
  leases[2].generation = 6;
  // Even malformed schedules cannot make two workers own the same
  // destination. Exercise all orders including non-adjacent duplicates.
  for (unsigned bits = 0; bits < 256; ++bits) {
    std::vector<bool> seen(pool.slots());
    bool increasing = true;
    for (size_t i = 0; i < moves.size(); ++i) {
      moves[i].destination = 4 + ((bits >> (i * 2)) & 3);
      increasing &= !i || moves[i - 1].destination < moves[i].destination;
    }
    for (size_t i = 0; i < moves.size(); ++i) {
      p::Move command;
      if (schedule.select(i, command) == Status::ok) {
        REQUIRE(!seen[command.destination]);
        seen[command.destination] = true;
      }
    }
    REQUIRE((schedule.validate() == Status::ok) == increasing);
  }
}

static void compare(Order logical, Order physical) {
  Geometry grid{3, 3, 7, 4, 2, 7, 35, logical};
  p::Pool pool{7, 3, 2, physical};
  Model model(grid);
  model.bounds = {{3, 7, 7, 3}, {2, 5, 8, 5}, {1, 0, 2, 0}};
  model.angles(1, 6, 10, Pairing::interleaved);
  std::vector<p::Lease> leases{{4, 2}, {}, {5, 1}, {}, {1, 1}, {7, 1}, {}};
  std::vector<p::Entry> entries{{1, 4}, {4, 0}, {7, 5}, {4, 0}, {5, 2}, {}, {}, {}, {}};
  std::vector<uint32_t> offsets{2, 1, 0};
  p::Table table{pool, location(entries), location(leases), location(offsets), 7, 3};
  Batch batch{grid, location(model.bounds)};
  Metrics stats;
  REQUIRE(t::run_host(p::Validate{batch, table}, 5, stats) == Status::ok);
  constexpr Layout rows = Layout::row_major;
  Pitched keys({pool.rows(), grid.width, rows, {q::Format::e4m3fn, q::Scaling::mx}});
  Pitched values_cache({pool.rows(), grid.values, rows, {q::Format::e2m1, q::Scaling::nvfp4}});
  auto k = keys.fill(values(pool.rows() * grid.width, 100));
  auto v = values_cache.fill(values(pool.rows() * grid.values, 101));
  p::View view{batch, table, {keys.tensor(), values_cache.tensor()}};
  REQUIRE(view.check() == Status::ok);
  const size_t pages[2][3]{{4, 0, 5}, {0, 2, 0}};
  std::fill(model.k_data.begin(), model.k_data.end(), 0);
  std::fill(model.v_data.begin(), model.v_data.end(), 0);
  for (size_t b = 0; b < 2; ++b) {
    for (size_t j = 0; j < model.bounds[b].keys; ++j) {
      size_t x = j + offsets[b];
      size_t page = pages[b][x / 3];
      for (size_t h = 0; h < 2; ++h) {
        size_t line = model.offset(b, j, h, 7, 2);
        size_t stored = page * 6 + (physical == Order::head_major ? h * 3 + x % 3 : x % 3 * 2 + h);
        std::copy_n(k.begin() + stored * 7, 7, model.k_data.begin() + line * 7);
        std::copy_n(v.begin() + stored * 35, 35, model.v_data.begin() + line * 35);
      }
    }
  }
  Pitched out_k({model.k_rows, grid.width, rows, {}});
  Pitched out_v({model.k_rows, grid.values, rows, {}});
  auto get = view.gather({out_k.output(), out_v.output()});
  REQUIRE(t::run_host(get, 7, stats) == Status::ok);
  out_k.expect(model.k_data);
  out_v.expect(model.v_data);
  REQUIRE(stats.elements == model.k_data.size() + model.v_data.size());
  auto bad = get;
  bad.output.keys = keys.output();
  REQUIRE(bad.check() == Status::overlap);
  Pitched q({model.q_rows, 7, Layout::column_major, {q::Format::bf16}});
  model.q_data = q.fill(model.q_data);
  Pitched bias({model.q_rows, 7, rows, {}});
  bias.fill(model.bias);
  Pitched y({model.q_rows, 35, rows, {}});
  model.dropout = 1.25f;
  for (size_t i = 0; i < model.eligible.size(); ++i) {
    Query query;
    REQUIRE(batch.query(i / 7, query) == Status::ok);
    size_t key = i % 7;
    int64_t delta = int64_t(query.position) - (query.sequence.key_origin + key);
    model.eligible[i] = delta >= 0 && (delta <= 2 || !key);
    model.kept[i] = i % 5 != 0;
  }
  auto bitmap_data = bitmap(model.kept, 7);
  Dropout dropout{{{}, location(bitmap_data), 1}, model.dropout};
  Scoring scoring{bias.tensor(), location(model.slopes), location(model.temperatures),
                  model.scale, model.cap};
  Rotary angles{location(model.rotations), 0, 10, 1, 6};
  Mask mask{Window::causal(2, 1), {}, {}};
  auto operation = view.attention(q.tensor(), y.output(), mask, scoring, angles, {}, dropout);
  Host host{13};
  auto truth = model.compute();
  REQUIRE(forward(host, operation).success());
  y.expect(truth.output, 1e-6, 1e-6);
  Plan plan;
  HostStorage workspace;
  REQUIRE(Plan::choose(grid, {13, 4, SIZE_MAX, Policy::split}, plan) == Status::ok);
  REQUIRE(workspace.allocate(plan) == Status::ok);
  REQUIRE(forward(host, operation, workspace.split()).success());
  y.expect(truth.output, 1e-6, 1e-6);
  leases[0].generation = 7;
  REQUIRE(forward(host, operation).status == Status::wrong_order);
}

int main() {
  coordinates();
  table_failures();
  write_failures();
  for (Order a : {Order::token_major, Order::head_major}) {
    for (Order b : {Order::token_major, Order::head_major}) {
      compare(a, b);
    }
  }
  return check::done("paged storage and attention");
}
