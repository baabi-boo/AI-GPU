// SPDX-License-Identifier: Apache-2.0
#include "checkpoint.hpp"

using namespace test;

namespace {

void retention() {
  auto lease = reserve();
  auto memory = lease.allocate(5 * page, Domain::system);
  auto first = memory.slice(0, page);
  auto capture = [&] { return Checkpoint::capture(lease, {{"M", memory}}); };
  write(memory, data(memory.size()));
  Journal book({10 * page, 5, 2, {}});
  REJECT(Code::out_of_range, book.export_record());
  REJECT(Code::out_of_range, book.read());
  REJECT(Code::out_of_range, book.compact(0));
  std::vector<Checkpoint> states;
  for (unsigned n = 1; n < 16; ++n) {
    fill(first, n);
    states.push_back(capture());
    auto current = book.append(states.back(), n - 1);
    VERIFY(current.number == n && current.depth == (n - 1) % 3);
    VERIFY(current.dependency == (current.depth ? n - 1 : 0));
    VERIFY(current.checksum == states.back().checksum());
    VERIFY(current.expanded_bytes == states.back().size());
    auto history = book.history();
    VERIFY(history.latest == n && history.entries.size() <= 5);
    VERIFY(!history.entries.front().dependency && history.retained_bytes <= 10 * page);
    std::size_t kept = 0;
    for (const auto& revision : history.entries) {
      kept += revision.bytes;
      auto target = book.read(revision.number);
      VERIFY(target.encode() == states[revision.number - 1].encode());
      auto record = book.export_record(revision.number);
      VERIFY(record.first.number == revision.number && record.second.size() == revision.bytes);
      auto actual = revision.dependency ? book.read(revision.dependency).apply(changes(record.second))
                                        : decoded(record.second);
      VERIFY(actual.encode() == target.encode());
    }
    VERIFY(kept == history.retained_bytes);
    VERIFY(book.read().read("M", 0, page) == Bytes(page, n));
  }
  REJECT(Code::out_of_range, book.read(1));
  REJECT(Code::out_of_range, book.compact(16));
  REJECT(Code::busy, book.append(states.back(), 14));
  book.compact(14);
  auto history = book.history();
  VERIFY(history.entries.size() == 2 && history.latest == 15);
  VERIFY(!history.entries[0].depth && history.entries[0].number == 14);
  VERIFY(history.entries[1].depth == 1 && history.entries[1].dependency == 14);
  VERIFY(book.read(14).encode() == states[13].encode());
  book.compact(0);
  VERIFY(book.history().entries.size() == 1 && book.read().encode() == states[14].encode());
  auto other = Checkpoint::capture(lease, {{"N", memory.map()}});
  VERIFY(!book.append(other).dependency && book.read().read("N", 0, page) == Bytes(page, 15));
}

void budgets() {
  REJECT(Code::invalid_argument, Journal({0, 1, 0, {}}));
  REJECT(Code::invalid_argument, Journal({page, 0, 1, {}}));
  REJECT(Code::invalid_argument, Journal({page, 1025, 1, {}}));
  REJECT(Code::invalid_argument, Journal({page, 1, 1024, {}}));
  Snapshot source;
  auto image = source.capture();
  auto same = image.since(image);
  Journal small({image.size() - 1, 16, 1, {}});
  REJECT(Code::out_of_memory, small.append(image));
  VERIFY(!small.history().latest);
  Journal single({image.size(), 16, 3, {}});
  single.append(image, 0);
  auto item = single.append(same, 1);
  VERIFY(item.number == 2 && !item.depth && item.bytes == image.size());
  VERIFY(single.history().entries.size() == 1);
  Journal limited({100 * page, 2, 0, {8 * page}});
  REJECT(Code::out_of_range, limited.append(image));
  Journal stream;
  REJECT(Code::out_of_range, stream.append(same, 0));
  stream.append(image);
  source.cache.advise(source.memory, {3, {}, false});
  auto changed = source.capture();
  auto delta = changed.since(image);
  REJECT(Code::busy, stream.append(delta, 2));
  VERIFY(stream.append(delta, 1).depth == 1);
  REJECT(Code::invalid_argument, stream.append(delta, 2));
  VERIFY(stream.history().latest == 2 && stream.read().encode() == changed.encode());
}

void publish() {
  auto image = Snapshot{}.capture();
  Journal log;
  auto alias = log;
  checks::Gate gate;
  std::atomic<int> committed{0};
  std::atomic<int> busy{0};
  std::vector<std::thread> clients;
  for (int i = 0; i < 8; ++i) {
    clients.emplace_back([&] {
      gate.hold();
      try {
        VERIFY(log.append(image, 0).number == 1);
        ++committed;
      } catch (const b2::Error& error) {
        VERIFY(error.code() == Code::busy);
        ++busy;
      }
    });
  }
  gate.wait(8);
  gate.open();
  for (auto& client : clients) {
    client.join();
  }
  VERIFY(committed == 1 && busy == 7 && alias.history().latest == 1);
  std::thread reader([&] {
    for (int i = 0; i < 24; ++i) {
      VERIFY(alias.read().checksum() == image.checksum());
    }
  });
  for (std::uint64_t revision = 1; revision <= 24; ++revision) {
    VERIFY(log.append(image).number == revision + 1);
    if (revision % 6 == 0) {
      log.compact(revision + 1);
    }
  }
  reader.join();
  VERIFY(log.history().entries.size() == 1 && log.history().latest == 25);
}

void dispatch() {
  auto lease = reserve();
  auto object = lease.allocate(page + 1, Domain::managed);
  object.prefetch(Domain::system);
  auto alias = object.map();
  b2::Context context;
  auto stream = context.stream();
  Bridge bridge(stream, lease);
  Journal book;
  REJECT(Code::wrong_context, book.capture(bridge, {{"a", reserve().allocate(1, Domain::local)}}));
  REJECT(Code::invalid_argument, book.capture(bridge, {}));
  b2::Graph graph;
  auto stale = book.capture(bridge, {{"b", object, object.info().version}});
  auto capture = book.capture(bridge, {{"a", object}, {"b", alias}});
  std::uint8_t pattern = 103;
  graph.add(bridge.fill(alias, &pattern, 1));
  auto save = graph.add(capture);
  pattern = 2;
  graph.add(bridge.fill(object, &pattern, 1));
  REJECT(Code::invalid_argument, graph.instantiate());
  auto sequence = graph.instantiate({b2::HazardPolicy::infer});
  VERIFY(sequence.info().stats.read_bytes == 2 * page);
  for (int revision = 1; revision <= 3; ++revision) {
    auto run = sequence.launch(stream);
    VERIFY(run.wait().ok());
    VERIFY(run.ticket(save).profile().bytes_read == 2 * page);
    VERIFY(book.read(revision).read("b") == Bytes(alias.size(), 103));
    VERIFY(alias.read() == Bytes(alias.size(), 2));
  }
  VERIFY(stream.submit(stale).wait().status == Code::busy);
  stream.reset();
  VERIFY(stream.submit(book.capture(bridge, {{"a", object}}, 1)).wait().status == Code::busy);
  stream.reset();
  VERIFY(book.history().latest == 3 && book.history().entries.size() == 3);
}

} // namespace

int main() {
  retention();
  budgets();
  publish();
  dispatch();
  return pass("bounded checkpoint journals, optimistic writers and graph ownership");
}
