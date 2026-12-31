// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"

#include <algorithm>
#include <numeric>
#include <random>
#include <set>

using namespace suite;

namespace {

void metadata() {
  const auto graph = Topology::grouped({2, 3, 1}, local, remote);
  CHECK(graph.size() == 6 && graph.endpoints().size() == 6);
  CHECK(graph.links().size() == 30 && graph.groups().size() == 3);
  CHECK(graph.groups()[1].members == std::vector<Rank>({2, 3, 4}));
  CHECK(graph.endpoint(4) == Endpoint{0, 1, 2});
  CHECK(graph.rank({0, 2, 0}) == 5 && graph.group(4) == 1);
  auto subset = graph.subset({5, 1, 0});
  CHECK(subset.endpoint(0) == graph.endpoint(5));
  CHECK(subset.endpoint(2) == graph.endpoint(0));
  CHECK(subset.size() == 3 && subset.groups().size() == 2 && subset.links().size() == 6);
  CHECK(subset.group(1) == subset.group(2) && subset.group(0) != subset.group(1));
  for (const auto& link : subset.links()) {
    CHECK(link.profile.fabric == (link.from && link.to ? Fabric::d2d : Fabric::pcie));
  }
  FAILS(Code::invalid_rank, graph.subset({0, 1, 0}));
  FAILS(Code::invalid_rank, graph.subset({7}));
  FAILS(Code::invalid_rank, graph.rank({0, 0, 0, 3}));
  FAILS(Code::invalid_rank, graph.endpoint(6));
  FAILS(Code::invalid_rank, Topology::uniform(0, remote));
  FAILS(Code::invalid_rank, Topology::grouped({0}, local, remote));
  FAILS(Code::invalid_rank, Topology::grouped({max_ranks, 1}, local, remote));
  FAILS(Code::invalid_rank, Topology::create({}, {}));
  const Endpoint a{0, 0, 0};
  const Endpoint b{1, 0, 0};
  FAILS(Code::invalid_argument, Topology::create({a, a}, {}));
  FAILS(Code::invalid_argument, Topology::create({a, b}, {{1, 1, local}}));
  FAILS(Code::invalid_rank, Topology::create({a, b}, {{0, 2, local}}));
  FAILS(Code::invalid_argument, Topology::create({a, b}, {{0, 1, local}, {0, 1, remote}}));
  FAILS(Code::disconnected, Topology::create({a, b}, {{0, 1, local}}));
  FAILS(Code::disconnected, Topology::create({a, b}, {{1, 0, local}}));
  FAILS(Code::invalid_argument,
        Topology::create({a, b}, {{0, 1, local, 0, 7}, {1, 0, remote, 0, 7}}));
  FAILS(Code::invalid_argument, Profile{Fabric::d2d, 1, 0}.validate());
  FAILS(Code::invalid_argument, Profile{Fabric(9), 1, 1}.validate());
  FAILS(Code::overflow, Profile{Fabric::local, 0, 999}.cost_ns(UINT64_MAX));
  CHECK(Profile{Fabric::network, 0, 1000}.serialization_ns(UINT64_MAX) == UINT64_MAX);
  FAILS(Code::overflow, Profile{Fabric::network, 1, 1000}.cost_ns(UINT64_MAX));
  CHECK(local.cost_ns(0) == 50 && local.serialization_ns(240001) == 1001);
  CHECK(std::strcmp(name(Fabric::network), "network") == 0);
  FAILS(Code::invalid_argument, graph.route(0));
  FAILS(Code::invalid_argument, graph.route(UINT64_MAX));
  auto routes = graph.route(1);
  FAILS(Code::invalid_rank, routes.path(0, 6));
  FAILS(Code::invalid_shape, routes.cycle_cost({1, 2}));
  FAILS(Code::invalid_rank, routes.cycle_cost({0, 1, 2, 3, 4, 4}));
  auto other = std::move(routes);
  FAILS(Code::invalid_argument, routes.sample_bytes());
  CHECK(other.sample_bytes() == 1);
}

void asymmetric() {
  constexpr Profile fast{Fabric::d2d, 7, 50000};
  constexpr Profile slow{Fabric::network, 1, 100};
  const auto graph = Topology::create(
      {{0, 0, 0}, {0, 0, 1}, {0, 1, 0}},
      {{0, 2, slow}, {0, 1, fast}, {1, 2, fast}, {2, 0, fast}, {1, 2, slow, 1}});
  CHECK(graph.route(1).path(0, 2) == std::vector<Rank>({0, 2}));
  auto routes = graph.route(4096);
  CHECK(routes.path(0, 2) == std::vector<Rank>({0, 1, 2}));
  CHECK(routes.path(2, 0) == std::vector<Rank>({2, 0}));
  CHECK(routes.path(2, 2) == std::vector<Rank>({2}));
  CHECK(routes.get(0, 2).latency_ns == 14);
  CHECK(routes.get(0, 2).bottleneck_bytes_per_us == fast.bytes_per_us);
  FAILS(Code::disconnected, graph.subset({1, 2}));
}

void random_routes() {
  std::mt19937 random(402);
  for (Rank count = 1; count <= 15; ++count) {
    bool improved = false;
    for (unsigned pass = 0; pass < 12; ++pass) {
      std::vector<Endpoint> points;
      std::vector<Link> links;
      const std::size_t bytes = 1 + random() % 30000;
      std::vector<std::vector<std::uint64_t>> times(count, std::vector<std::uint64_t>(count, UINT64_MAX / 4));
      for (Rank from = 0; from < count; ++from) {
        points.push_back({from, 0, 0});
        times[from][from] = 0;
        for (Rank to = 0; to < count; ++to) {
          if (to == from || (to != (from + 1) % count && random() % 2)) {
            continue;
          }
          const std::uint32_t latency = random() % 400;
          const std::uint32_t rate = random() % 80000 + 1;
          links.push_back({from, to, {Fabric::network, latency, rate}});
          times[from][to] = latency + (bytes * 1000 + rate - 1) / rate;
        }
      }
      std::shuffle(links.begin(), links.end(), random);
      auto routes = Topology::create(points, links).route(bytes);
      // Independent all-pairs recurrence.
      for (Rank k = 0; k < count; ++k) {
        for (Rank i = 0; i < count; ++i) {
          for (Rank j = 0; j < count; ++j) {
            times[i][j] = std::min(times[i][j], times[i][k] + times[k][j]);
          }
        }
      }
      for (Rank i = 0; i < count; ++i) {
        for (Rank j = 0; j < count; ++j) {
          const auto& route = routes.get(i, j);
          CHECK(route.estimated_ns == times[i][j]);
          const auto path = routes.path(i, j);
          CHECK(path.front() == i && path.back() == j && route.links.size() + 1 == path.size());
          CHECK(std::set<Rank>(path.begin(), path.end()).size() == path.size());
          std::uint64_t charged = 0;
          for (std::size_t leg = 0; leg < route.links.size(); ++leg) {
            const auto& link = routes.topology().links().at(route.links[leg]);
            CHECK(link.from == path[leg] && link.to == path[leg + 1]);
            charged += link.profile.cost_ns(bytes);
          }
          CHECK(charged == times[i][j]);
        }
      }
      const Rank first = random() % count;
      auto order = routes.ring(first);
      CHECK(order.front() == first);
      CHECK(std::set<Rank>(order.begin(), order.end()).size() == count);
      std::vector<Rank> simple{first};
      while (simple.size() < count) {
        Rank choice = every_rank;
        for (Rank v = 0; v < count; ++v) {
          if (std::find(simple.begin(), simple.end(), v) == simple.end()
              && (choice == every_rank || times[simple.back()][v] < times[simple.back()][choice])) {
            choice = v;
          }
        }
        simple.push_back(choice);
      }
      CHECK(routes.cycle_cost(order) <= routes.cycle_cost(simple));
      improved |= routes.cycle_cost(order) < routes.cycle_cost(simple);
    }
    if (count == 15) {
      CHECK(improved);
    }
  }
}

void estimates() {
  std::vector<Endpoint> points{{0, 0, 0}, {0, 1, 0}, {0, 2, 0}, {0, 3, 0}};
  const Profile profile{Fabric::network, 100, 1000};
  const auto direct = Topology::uniform(4, profile);
  auto shared = direct.links();
  for (auto& link : shared) {
    link.contention = 9;
  }
  auto contended = Topology::create(points, shared);
  auto request = Request::all_to_all(Type::f32, 20);
  auto a = Plan::compile(direct, request, {Algorithm::pairwise});
  auto b = Plan::compile(contended, request, {Algorithm::pairwise});
  CHECK(a.estimate().payload_bytes == 960 && b.estimate().payload_bytes == 960);
  CHECK(a.estimate().estimated_ns == 3 * (100 + 80));
  CHECK(b.estimate().estimated_ns == 3 * (100 + 320));
  CHECK(b.estimate().routed_bytes == 960 && b.estimate().rounds == 3);
  for (const auto& link : b.links()) {
    CHECK(link.transfers == 1 && link.busy_ns == 80 && link.bytes == 80);
  }
  for (Rank rank = 0; rank < 4; ++rank) {
    const auto& stats = b.local(rank).stats;
    CHECK(stats.sends == 3 && stats.receives == 3 && stats.combines == 0);
    CHECK(stats.sent_bytes == 240 && stats.received_bytes == 240);
  }
  auto ranked = Plan::compile(contended, request);
  CHECK(ranked.candidates().size() == algorithms.size() - 1);
  for (const auto& candidate : ranked.candidates()) {
    CHECK(candidate.feasible() && candidate.estimate.estimated_ns >= ranked.estimate().estimated_ns);
  }
}

} // namespace

int main() {
  metadata();
  asymmetric();
  random_routes();
  estimates();
  return done("topology and routes");
}
