// SPDX-License-Identifier: Apache-2.0

#include "aigpu_flash/paged/session.hpp"
#include "tensor_fixture.hpp"

#include <cstring>
#include <limits>
#include <set>

using namespace tensor_fixture;
using namespace aigpu::flash;
namespace p = aigpu::flash::paged;
constexpr Layout rows = Layout::row_major;

static void edit_limits() {
  p::Config config{{1, 2, 8, 2, 1, 1, 1}, {4, 2, 1}};
  p::Config::Size bytes;
  REQUIRE(config.describe(bytes) == Status::ok);
  REQUIRE(bytes.stride == 5 && bytes.total == 164);
  config.table_budget = bytes.total - 1;
  p::Snapshot snapshot;
  REQUIRE(p::Snapshot::empty(config, snapshot) == Status::insufficient_storage);
  REQUIRE(!snapshot.active() && snapshot.epoch() == 0);
  config.table_budget = bytes.total;
  config.schedule_budget = 64 + 3 * sizeof(p::Move);
  REQUIRE(p::Snapshot::empty(config, snapshot) == Status::ok);
  REQUIRE(snapshot.bytes() == bytes.total && snapshot.validate() == Status::ok);
  p::Change change;
  REQUIRE(p::Change::fresh(0, 1, 0, change) == Status::invalid_shape);
  REQUIRE(p::Change::fresh(3, 1, UINT32_MAX - 1, change) == Status::overflow);
  REQUIRE(p::Change::fresh(3, 1, UINT32_MAX - 2, change) == Status::ok);
  p::Demand demand;
  demand.copies = UINT64_MAX;
  demand.incoming = 1;
  REQUIRE(demand.check(config.pool) == Status::overflow);
  demand.available = 5;
  REQUIRE(demand.check(config.pool) == Status::malformed);
  REQUIRE(snapshot.demand({}, demand) == Status::invalid_shape);
  REQUIRE(snapshot.demand({nullptr, 1}, demand) == Status::insufficient_storage);
  REQUIRE(snapshot.demand({&change, 1}, demand) == Status::ok);
  REQUIRE(demand.writes() == 3 && demand.new_pages == 2 && demand.shortfall() == 0);
  p::Transaction transaction;
  REQUIRE(p::Transaction::prepare(snapshot, {&change, 1}, transaction, 1) == Status::wrong_order);
  REQUIRE(p::Transaction::prepare(snapshot, {&change, 1}, transaction, UINT64_MAX) == Status::ok);
  REQUIRE(transaction.future().demand({&change, 1}, demand) == Status::overflow);
  REQUIRE(p::Change::fresh(4, 2, 3, change) == Status::ok);
  REQUIRE(snapshot.demand({&change, 1}, demand) == Status::insufficient_storage);
  size_t required;
  REQUIRE(config.schedule_bytes(demand, required) == Status::insufficient_storage);
  REQUIRE(required == 128);
  change.append = 9;
  REQUIRE(snapshot.demand({&change, 1}, demand) == Status::invalid_shape);
  change.append = 1;
  change.skip = 1;
  REQUIRE(snapshot.demand({&change, 1}, demand) == Status::invalid_argument);
  change.keep = 1;
  change.source = 0;
  REQUIRE(snapshot.demand({&change, 1}, demand) == Status::invalid_shape);
  change.append = UINT32_MAX;
  REQUIRE(snapshot.demand({&change, 1}, demand) == Status::overflow);
  REQUIRE(p::Change::suffix(0, {0, 1, 0, UINT32_MAX}, 0, 1, 0, change) == Status::overflow);
}

static void rollback() {
  p::Config config{{1, 1, 3, 1, 1, 2, 1}, {2, 2, 1}};
  Pitched cache_k({4, 2, rows, {}}), cache_v({4, 1, rows, {}});
  Pitched k({1, 2, rows, {}}), v({1, 1, rows, {}});
  p::HostCache session;
  p::Pair cache{cache_k.output(), cache_v.output()};
  REQUIRE(p::HostCache::open(p::Local(0), config, cache, session) == Status::invalid_argument);
  REQUIRE(p::HostCache::open(p::Local(3), config, cache, session) == Status::ok);
  p::Change change;
  REQUIRE(p::Change::fresh(1, 1, 9, change) == Status::ok);
  p::Update result;
  k.fill({3, 7});
  v.fill({9});
  p::Pair incoming{k.tensor(), v.tensor()};
  REQUIRE(session.update({&change, 1}, {}, result) == Status::invalid_shape);
  REQUIRE(session.update({&change, 1}, incoming, result) == Status::ok);
  REQUIRE(result.epoch == 2 && session.validate() == Status::ok);
  Sequence current;
  REQUIRE(session.current().lookup(0, current) == Status::ok);
  REQUIRE(p::Change::suffix(0, current, 1, 1, 1, change) == Status::ok);
  k.fill({2, 4});
  float bad = std::numeric_limits<float>::infinity();
  std::memcpy(v.data.data(), &bad, sizeof(bad));
  REQUIRE(session.stage({&change, 1}, incoming, result) == Status::nonfinite);
  REQUIRE(session.current().epoch() == 2 && !session.staged());
  Pitched out_k({3, 2, rows, {}}), out_v({3, 1, rows, {}});
  p::Pair out{out_k.output(), out_v.output()};
  Metrics metrics;
  REQUIRE(session.gather(out, metrics) == Status::ok);
  out_k.expect({3, 7, 0, 0, 0, 0});
  out_v.expect({9, 0, 0});
  v.fill({11});
  REQUIRE(session.stage({&change, 1}, incoming, result) == Status::ok);
  REQUIRE(session.gather(out, metrics, true) == Status::ok);
  out_k.expect({3, 7, 2, 4, 0, 0});
  out_v.expect({9, 11, 0});
  uint64_t failed_epoch = result.epoch;
  REQUIRE(session.stage({&change, 1}, incoming, result) == Status::wrong_order);
  REQUIRE(session.cancel(failed_epoch) == Status::ok);
  REQUIRE(session.stage({&change, 1}, incoming, result) == Status::ok);
  REQUIRE(result.epoch > failed_epoch);
  REQUIRE(session.commit(failed_epoch) == Status::wrong_order);
  REQUIRE(session.cancel(failed_epoch) == Status::wrong_order);
  REQUIRE(session.prune({&change, 1}, result) == Status::invalid_argument);
  p::Change accept{0, 0, 1, 0, 9, 1, 9};
  REQUIRE(session.prune({&accept, 1}, result) == Status::ok);
  REQUIRE(!result.demand.writes() && session.preview().epoch() == result.epoch);
  REQUIRE(session.commit(result.epoch) == Status::ok);
  REQUIRE(session.gather(out, metrics) == Status::ok);
  out_v.expect({9, 0, 0});
  p::Demand demand;
  REQUIRE(p::Change::fresh(3, 1, 0, change) == Status::ok);
  REQUIRE(session.demand({&change, 1}, demand) == Status::insufficient_storage);
  REQUIRE(demand.available == 1 && demand.shortfall() == 1);
  REQUIRE(session.update({&change, 1}, {}, result) == Status::insufficient_storage);
  change = {};
  REQUIRE(session.update({&change, 1}, {}, result) == Status::ok);
  p::Occupancy occupancy;
  REQUIRE(session.current().occupancy(occupancy) == Status::ok);
  REQUIRE(occupancy.free == 2 && !occupancy.logical && !occupancy.shared);
}

struct Random {
  uint32_t seed = 0x1234;

  uint32_t next(uint32_t limit) {
    seed = seed * 1664525u + 1013904223u;
    return (seed >> 8) % limit;
  }
};

struct Token {
  std::vector<float> k;
  std::vector<float> v;
};

using History = std::vector<std::vector<Token>>;

static void inspect(const p::Snapshot& snapshot, const History& truth, bool staged,
                    p::HostCache& cache, Pitched& keys, Pitched& vals) {
  REQUIRE(cache.validate(staged) == Status::ok);
  const auto& grid = snapshot.config().grid;
  const auto& pool = snapshot.config().pool;
  std::vector<float> k(grid.kv_rows() * grid.width, 0);
  std::vector<float> v(grid.kv_rows() * grid.values, 0);
  std::set<size_t> tokens;
  std::set<size_t> pages;
  uint32_t logical = 0;
  uint32_t references = 0;
  for (size_t b = 0; b < truth.size(); ++b) {
    p::Mapping mapping;
    REQUIRE(snapshot.map(b, mapping) == Status::ok && mapping.length == truth[b].size());
    std::set<size_t> blocks;
    for (size_t i = 0; i < truth[b].size(); ++i) {
      size_t slot;
      REQUIRE(mapping.resolve(i, slot) == Status::ok);
      tokens.insert(slot);
      pages.insert(slot / pool.tokens);
      blocks.insert(slot / pool.tokens);
      ++logical;
      for (size_t h = 0; h < grid.kv_heads; ++h) {
        size_t row = (b * grid.kv_heads + h) * grid.keys + i;
        std::copy_n(truth[b][i].k.begin() + h * grid.width, grid.width,
                    k.begin() + row * grid.width);
        std::copy_n(truth[b][i].v.begin() + h * grid.values, grid.values,
                    v.begin() + row * grid.values);
      }
    }
    references += blocks.size();
  }
  p::Occupancy counts;
  REQUIRE(snapshot.occupancy(counts) == Status::ok);
  REQUIRE(counts.logical == logical && counts.physical == tokens.size());
  REQUIRE(counts.allocated == pages.size() && counts.free + counts.allocated == pool.pages);
  REQUIRE(counts.slack + tokens.size() == pages.size() * pool.tokens);
  REQUIRE(counts.saved_tokens() == logical - tokens.size());
  REQUIRE(counts.saved_pages() == references - pages.size());
  Metrics metrics;
  REQUIRE(cache.gather({keys.output(), vals.output()}, metrics, staged) == Status::ok);
  keys.expect(k);
  vals.expect(v);
}

static void stress(uint32_t width, q::Specification key_format, q::Specification value_format) {
  Geometry grid{4, 3, 13, 4, 2, 33, 5, Order::head_major};
  p::Pool pool{112, width, 2, Order::head_major};
  p::Config config{grid, pool};
  Pitched k_cache({pool.rows(), 33, rows, key_format});
  Pitched v_cache({pool.rows(), 5, rows, value_format});
  Pitched out_k({grid.kv_rows(), 33, rows, {}});
  Pitched out_v({grid.kv_rows(), 5, rows, {}});
  p::HostCache session;
  REQUIRE(p::HostCache::open(p::Local(11), config, {k_cache.output(), v_cache.output()}, session)
          == Status::ok);
  History old(4);
  Random random;
  for (unsigned step = 0; step < 36; ++step) {
    p::Change changes[4];
    History next(4);
    size_t incoming_count = 0;
    for (unsigned batch = 0; batch < 4; ++batch) {
      uint32_t source = random.next(4);
      Sequence sequence;
      REQUIRE(session.current().lookup(source, sequence) == Status::ok);
      uint32_t keep = random.next(sequence.keys + 1);
      uint32_t skip = random.next(sequence.keys + 1 - keep);
      uint32_t append = random.next(14 - keep);
      auto& change = changes[batch];
      REQUIRE(p::Change::fresh(keep + append, 0, sequence.key_origin + skip, change) == Status::ok);
      if (keep) {
        change.source = source;
        change.skip = skip;
        change.keep = keep;
        change.append = append;
        change.retention = random.next(4) ? p::Retention::share : p::Retention::compact;
        auto first = old[source].begin() + skip;
        next[batch].assign(first, first + keep);
      }
      incoming_count += append;
    }
    p::Demand demand;
    REQUIRE(session.demand({changes, 4}, demand) == Status::ok);
    REQUIRE(demand.incoming == incoming_count);
    size_t input_rows = std::max<size_t>(incoming_count * 2, 1);
    Pitched input_k({input_rows, 33, Layout::column_major, {q::Format::bf16}});
    Pitched input_v({input_rows, 5, rows, {q::Format::f16}});
    auto k = input_k.fill(signal(input_rows * 33, 101 + step));
    auto v = input_v.fill(signal(input_rows * 5, 2001 + step));
    Encoded expected_k({input_rows, 33, rows, key_format});
    Encoded expected_v({input_rows, 5, rows, value_format});
    expected_k.fill(k);
    expected_v.fill(v);
    k = expected_k.values();
    v = expected_v.values();
    size_t ordinal = 0;
    for (size_t b = 0; b < 4; ++b) {
      for (size_t i = 0; i < changes[b].append; ++i) {
        auto key = k.begin() + ordinal * 66;
        auto value = v.begin() + ordinal * 10;
        next[b].push_back({{key, key + 66}, {value, value + 10}});
        ++ordinal;
      }
    }
    p::Pair pair = incoming_count ? p::Pair{input_k.tensor(), input_v.tensor()} : p::Pair{};
    p::Update result;
    REQUIRE(session.stage({changes, 4}, pair, result) == Status::ok);
    REQUIRE(result.metrics.elements == demand.writes() * 76);
    inspect(session.current(), old, false, session, out_k, out_v);
    inspect(session.preview(), next, true, session, out_k, out_v);
    if (random.next(5)) {
      REQUIRE(session.commit(result.epoch) == Status::ok);
      old = std::move(next);
    } else {
      REQUIRE(session.cancel(result.epoch) == Status::ok);
    }
  }
  k_cache.packed();
  v_cache.packed();
}

int main() {
  edit_limits();
  rollback();
  stress(1, formats[0], formats[1]);
  stress(2, formats[11], formats[12]);
  stress(4, formats[16], formats[10]);
  stress(7, formats[13], formats[15]);
  return check::done("transactional cache updates");
}
