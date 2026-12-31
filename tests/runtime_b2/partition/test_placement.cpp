// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

#include <array>
#include <random>
#include <set>

using namespace fixture;

static void descriptors() {
  THROWS(Code::invalid_argument, Fabric({}, {account()}));
  THROWS(Code::invalid_argument, Fabric({device()}, {}));
  THROWS(Code::invalid_argument, Fabric({device()}, {account(0)}));
  THROWS(Code::invalid_argument, Fabric({device()}, {account(), account()}));
  THROWS(Code::invalid_argument, Fabric({device(), device()}, {account()}));
  THROWS(Code::invalid_argument, Fabric({Device{}}, {account()}));
  auto bad = device();
  bad.capacity.channels = 0;
  THROWS(Code::invalid_argument, Fabric({bad}, {account()}));
  bad = device();
  bad.bytes_per_channel = SIZE_MAX;
  THROWS(Code::out_of_range, Fabric({bad}, {account()}));
  THROWS(Code::invalid_argument, Fabric({device()}, {account()}, {{0, 0, 0, 1}}));
  THROWS(Code::out_of_range, Fabric({device()}, {account()}, {{0, 1, 1, 1}}));
  THROWS(Code::invalid_argument,
         Fabric({device(), device(1)}, {account()}, {{1, 0, 1, 1}, {1, 0, 2, 2}}));
  auto fabric = pair();
  auto inventory = fabric.inventory();
  CHECK(inventory.revision && inventory.devices.size() == 2 && inventory.routes.size() == 3);
  CHECK(inventory.slices.empty() && inventory.tenants.size() == 2);
  auto mask = device().capacity;
  CHECK(mask.contains(inventory.devices[0].free) && mask.without(mask).empty());
  CHECK(Units::count(mask).queues == 4);
  THROWS(Code::invalid_argument, fabric.preview(1, {}));
  THROWS(Code::invalid_argument, fabric.preview(1, std::vector<Request>(max_gang+1, pick())));
  THROWS(Code::access_denied, fabric.preview(99, {pick()}));
  THROWS(Code::out_of_range, fabric.preview(1, {pick(3)}));
  auto request = pick();
  request.exact.channels = 2;
  THROWS(Code::invalid_argument, fabric.preview(1, {request}));
  request.device = 0;
  request.exact.channels = 1;
  THROWS(Code::invalid_argument, fabric.preview(1, {request}));
  request.exact.channels = 10;
  THROWS(Code::invalid_argument, fabric.preview(1, {request}));
  request = pick(0);
  request.units.cache_ways = 0;
  THROWS(Code::invalid_argument, fabric.preview(1, {request}));
  request.units.cache_ways = 1;
  request.execution.workers = 2;
  THROWS(Code::invalid_argument, fabric.preview(1, {request}));
  request.units.queues = 2;
  request.execution.staging_limit = SIZE_MAX;
  THROWS(Code::out_of_range, fabric.preview(1, {request}));
  request = pick(0);
  request.execution.slab_size = 17;
  THROWS(Code::invalid_argument, fabric.provision(1, {pick(), request}));
  request.execution.slab_size = 256;
  request.execution.memory_limit += 1;
  THROWS(Code::out_of_memory, fabric.preview(1, {request}));
  request.units.channels = 2;
  CHECK(fabric.preview(1, {request}).assignments.size() == 1);
  Policy policy;
  policy.search_nodes = 0;
  THROWS(Code::out_of_range, fabric.preview(1, {pick()}, policy));
  policy.search_nodes = 1;
  THROWS(Code::out_of_range, fabric.preview(1, {pick(), pick()}, policy));
  policy.affinity = static_cast<Affinity>(20);
  THROWS(Code::invalid_argument, fabric.preview(1, {pick()}, policy));
  CHECK(fabric.inventory().revision == inventory.revision);
  auto moved = std::move(fabric);
  THROWS(Code::invalid_handle, fabric.inventory());
  CHECK(moved.inventory().revision == inventory.revision);
}

static void fixed_and_dynamic() {
  auto fabric = pair();
  auto first = pick(0);
  auto fixed = first;
  fixed.exact = {1, 16, 2, UINT64_C(1) << 63};
  THROWS(Code::busy, fabric.provision(1, {fixed, fixed}));
  auto plan = fabric.preview(1, {first, fixed});
  CHECK(plan.searched == 2 && plan.tenant == 1 && plan.assignments.size() == 2);
  CHECK(plan.assignments[0].masks.clusters == 2 && plan.assignments[0].masks.queues == 8);
  CHECK(plan.assignments[1].masks.queues == fixed.exact.queues);
  CHECK(!plan.assignments[0].masks.overlaps(plan.assignments[1].masks));
  const auto billed = plan.assignments[0].charge();
  CHECK(billed.contexts == 1 && billed.workers == 1 && billed.staging_bytes == 4096);
  CHECK(billed.trace_slots == 32 && billed.bandwidth_units == 10);
  Policy policy;
  policy.expected_revision = plan.revision;
  auto jobs = fabric.provision(1, {first, fixed}, policy);
  CHECK(jobs[1].info().assignment.masks.clusters == fixed.exact.clusters);
  THROWS(Code::busy, fabric.provision(1, {pick(1)}, policy));
  THROWS(Code::busy, fabric.provision(2, {fixed}));
  auto view = fabric.inventory();
  CHECK(view.devices[0].free.channels == 0xa0);
  CHECK(view.devices[0].available_bandwidth == 80 && view.devices[1].available_bandwidth == 100);
  CHECK(view.tenants[0].used.contexts == 2 && view.tenants[1].used.contexts == 0);
  CHECK(view.tenants[0].used.dependencies == 131072);
  auto spread = Policy{};
  spread.placement = Placement::spread;
  CHECK(fabric.preview(2, {pick()}, spread).assignments[0].device == 1);
  CHECK(fabric.preview(2, {pick()}).assignments[0].device == 0);
  spread.mutual_peers = true;
  THROWS(Code::out_of_memory, fabric.preview(2, {first, first}, spread));
  auto adjacent = fabric.preview(2, {first, pick()}, spread);
  CHECK(adjacent.assignments[0].device == 0 && adjacent.assignments[1].device == 1);
  spread.affinity = Affinity::distinct_boards;
  THROWS(Code::out_of_memory, fabric.preview(2, {first, pick()}, spread));
  spread.affinity = Affinity::same_board;
  CHECK(fabric.preview(2, {first, pick()}, spread).assignments[1].device == 1);
  spread.affinity = Affinity::same_device;
  auto peers = fabric.preview(2, {pick(), pick()}, spread);
  CHECK(peers.assignments[0].device == 1 && peers.assignments[1].device == 1);
  spread.affinity = Affinity::distinct_devices;
  THROWS(Code::out_of_memory, fabric.preview(2, {pick(), pick(), pick()}, spread));
  auto ref = jobs[0].context();
  jobs.clear();
  CHECK(fabric.inventory().slices.size() == 1);
  ref.reset();
  CHECK(fabric.inventory().slices.empty());
}

static void budgets() {
  const auto base = pick();
  auto limit = Assignment{0, {}, base.bandwidth_units, base.execution}.charge();
  for (auto field : {&Budget::workers, &Budget::contexts, &Budget::memory_bytes,
                     &Budget::staging_bytes, &Budget::queue_slots, &Budget::dependencies,
                     &Budget::trace_slots, &Budget::bandwidth_units}) {
    auto low = limit;
    --(low.*field);
    Fabric fabric({device()}, {{7, low}, {4, limit}});
    THROWS(Code::access_denied, fabric.preview(7, {base}));
    THROWS(Code::access_denied, fabric.provision(4, {base, base}));
    auto one = fabric.provision(4, {base})[0];
    THROWS(Code::access_denied, fabric.preview(4, {base}));
    auto stats = fabric.inventory();
    CHECK(stats.tenants[0].tenant.id == 4);
    CHECK(stats.tenants[0].used.*field == limit.*field);
    CHECK(stats.tenants[1].used.*field == 0);
    one.close();
    CHECK(fabric.inventory().tenants[0].used.*field == 0);
  }
}

static bool enumerate(const std::vector<Request>& jobs, Affinity affinity,
                      std::array<int, 3>& slots, std::array<int, 3>& shares,
                      std::size_t i, unsigned seen) {
  if (i == jobs.size()) {
    return true;
  }
  const auto& request = jobs[i];
  const int count = request.units.clusters;
  const int units = request.bandwidth_units;
  for (unsigned device = 0; device < slots.size(); ++device) {
    if (request.device != any_device && request.device != device) {
      continue;
    }
    const auto bit = 1u << device;
    const auto board = device == 2 ? 4u : 3u;
    if ((affinity == Affinity::same_device && (seen & ~bit))
        || (affinity == Affinity::same_board && (seen & ~board))
        || (affinity == Affinity::distinct_boards && (seen & board))
        || (affinity == Affinity::distinct_devices && (seen & bit))) {
      continue;
    }
    if (slots[device] < count || shares[device] < units) {
      continue;
    }
    slots[device] -= count;
    shares[device] -= units;
    if (enumerate(jobs, affinity, slots, shares, i+1, seen | bit)) {
      return true;
    }
    slots[device] += count;
    shares[device] += units;
  }
  return false;
}

static void compare_search() {
  Fabric fabric({device(), device(1), device(2)}, {account()});
  std::mt19937 random(93843);
  unsigned backtracked = 0;
  for (unsigned pass = 0; pass < 4096; ++pass) {
    Policy policy;
    policy.affinity = static_cast<Affinity>(random() % 5);
    policy.placement = static_cast<Placement>(random() % 2);
    std::vector<Request> jobs(1 + random() % 6, pick());
    for (auto& item : jobs) {
      if (random() % 3 == 0) {
        item.device = random() % 3;
      }
      item.units.clusters = 1 + random() % 3;
      item.bandwidth_units = 1 + random() % 70;
    }
    std::array<int, 3> slots{4, 4, 4};
    std::array<int, 3> shares{100, 100, 100};
    if (!enumerate(jobs, policy.affinity, slots, shares, 0, 0)) {
      THROWS(Code::out_of_memory, fabric.preview(1, jobs, policy));
      continue;
    }
    const auto candidate = fabric.preview(1, jobs, policy);
    backtracked += candidate.searched > jobs.size();
    std::array<Masks, 3> claimed{};
    std::array<std::size_t, 3> rates{};
    for (std::size_t i = 0; i < jobs.size(); ++i) {
      const auto& assigned = candidate.assignments[i];
      auto ordinal = assigned.device;
      CHECK(ordinal < 3 && (jobs[i].device == any_device || jobs[i].device == ordinal));
      CHECK(Units::count(assigned.masks).clusters == jobs[i].units.clusters);
      CHECK(!assigned.masks.overlaps(claimed[ordinal]));
      claimed[ordinal] = claimed[ordinal].united(assigned.masks);
      CHECK(device().capacity.contains(claimed[ordinal]));
      rates[ordinal] += assigned.bandwidth_units;
      CHECK(rates[ordinal] <= 100);
    }
  }
  CHECK(backtracked > 0);
}

static void concurrent_provision() {
  auto fabric = pair();
  const auto preview = fabric.preview(1, {pick(), pick()});
  Policy policy;
  policy.expected_revision = preview.revision;
  std::atomic<unsigned> wins{0};
  std::vector<std::thread> threads;
  for (unsigned i = 0; i < 12; ++i) {
    threads.emplace_back([&] {
      try {
        auto jobs = fabric.provision(1, {pick(), pick()}, policy);
        ++wins;
        CHECK(jobs.size() == 2 && jobs[0].id() != jobs[1].id());
      } catch (const Error& failure) {
        CHECK(failure.code() == Code::busy);
      }
    });
  }
  for (auto& worker : threads) {
    worker.join();
  }
  CHECK(wins == 1 && fabric.inventory().slices.empty());
}

int main() {
  descriptors();
  fixed_and_dynamic();
  budgets();
  compare_search();
  concurrent_provision();
  std::puts("partition admission and 4096 independent feasibility comparisons: PASS");
}
