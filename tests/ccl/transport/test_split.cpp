// SPDX-License-Identifier: Apache-2.0
#include "../check.hpp"
#include <aigpu/ccl/transport.hpp>

#include <filesystem>
#include <future>

namespace {

using namespace suite;
using namespace aigpu::ccl::transport;
using namespace std::chrono_literals;

std::size_t descriptor_count() {
  namespace fs = std::filesystem;
  return std::distance(fs::directory_iterator("/proc/self/fd"), fs::directory_iterator());
}

void groups() {
  auto world = Communicator::local(8, 91, {}, 1024);
  const auto topology = network(world.size());
  std::vector<std::future<void>> threads;
  for (const auto& parent : world) {
    threads.push_back(std::async(std::launch::async, [&, parent] {
      const auto rank = parent.rank();
      std::optional<std::uint32_t> color;
      if (rank < 6) {
        color = rank % 2;
      } else if (rank == 6) {
        color = UINT32_MAX;
      }
      auto result = parent.split(92, color, 10 - (rank / 3), {700, 10s});
      CHECK(result.report.tag == 700 && result.report.sequence == 1);
      auto concurrent = std::async(std::launch::async, [parent] {
        auto result = parent.lengths(2 * parent.rank(), {1849, 12s});
        CHECK(result.lengths == Shape{0, 2, 4, 6, 8, 10, 12, 14});
      });
      if (rank == 7) {
        CHECK(!result.child && result.members.empty());
      } else {
        CHECK(result.child.has_value());
        const auto& child = *result.child;
        CHECK(child.epoch() == 92 && child.rank() < result.members.size());
        CHECK(result.members[child.rank()] == rank);
        if (rank == 6) {
          CHECK(result.members == std::vector<Rank>{6});
        } else if (rank % 2) {
          CHECK(result.members == std::vector<Rank>{3, 5, 1});
        } else {
          CHECK(result.members == std::vector<Rank>{4, 0, 2});
        }
        auto tensors = TensorPlan::compile(topology.subset(result.members),
            TensorRequest::all_gather(Type::i8, {child.size()}, 0));
        auto value = static_cast<std::uint8_t>(rank);
        auto gathered = child.execute(tensors, {&value, 1}, {1122, 10s});
        CHECK(gathered.local.bytes == Bytes(result.members.begin(), result.members.end()));
        auto nested = child.split(93, 1, rank);
        CHECK(nested.child && nested.child->size() == child.size());
        CHECK(nested.child->rank() == (rank == 6 ? 0 : rank / 2));
        CHECK(nested.child->barrier().sequence == 1);
        nested.child->abort();
        CHECK(nested.child->progress().aborted && !child.progress().aborted);
        CHECK(child.barrier().sequence == 3);
      }
      concurrent.get();
      CHECK(parent.barrier().sequence == 3);
      auto all = parent.split(94, 88);
      CHECK(all.members == std::vector<Rank>{0, 1, 2, 3, 4, 5, 6, 7});
      CHECK(all.child->rank() == rank);
      parent.abort();
      CHECK(all.child->barrier({6, 5s}).sequence == 1);
    }));
  }
  for (auto& result : threads) {
    result.get();
  }
}

void mismatch() {
  auto pair = Communicator::local(2, 2);
  auto remote = std::async(std::launch::async, [&] {
    FAILS(Code::invalid_order, pair[1].split(4, 13));
  });
  FAILS(Code::invalid_order, pair[0].split(3, 13));
  remote.get();
  CHECK(pair[0].progress().aborted && pair[1].progress().aborted);
  auto single = Communicator::local(1, 2);
  FAILS(Code::invalid_argument, single[0].split(2, 1));
  CHECK(single[0].progress().aborted);
}

void repeated() {
  auto group = Communicator::local(2, 9);
  auto work = [](Communicator comm) {
    for (std::uint64_t epoch = 10; epoch < 50; ++epoch) {
      auto result = comm.split(epoch, 777);
      CHECK(result.child && result.child->epoch() == epoch);
      CHECK(result.child->barrier().sequence == 1);
    }
  };
  auto remote = std::async(std::launch::async, work, group[1]);
  work(group[0]);
  remote.get();
}

} // namespace

int main() {
  auto before = descriptor_count();
  groups();
  mismatch();
  repeated();
  CHECK(descriptor_count() == before);
  return suite::done("independent subgroups");
}
