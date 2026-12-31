// SPDX-License-Identifier: Apache-2.0
#include "corpus.hpp"
#include <aigpu/graph.hpp>
#include <array>
#include <atomic>
#include <random>
#include <thread>

using namespace suite;

namespace {

void arguments() {
  codec::Options options;
  options.input_limit = 9;
  options.output_limit = 8;
  options.block_limit = 1;
  auto decoder = Decoder::software(options);
  expect(!decoder.uses_port() && decoder.options().block_limit == 1, "wrong backend or options");
  const std::uint8_t zero = 0;
  const Request request{Format::lz4};
  fail(Code::invalid_argument, [&] { Decoder::port({}); });
  fail(Code::invalid_argument, [&] { decoder.decode(request, nullptr, 1, 1); });
  fail(Code::invalid_argument, [&] { decoder.decode({Format(255)}, &zero, 1, 1); });
  fail(Code::out_of_range, [&] { decoder.decode(request, &zero, SIZE_MAX, 1); });
  fail(Code::out_of_range, [&] { decoder.decode(request, &zero, 1, SIZE_MAX); });
  options.cycle_limit = 0;
  fail(Code::invalid_argument, [&] { Decoder::software(options); });
  expect(decoder.stats().attempts == 0, "invalid arguments counted as attempts");
  auto moved = std::move(decoder);
  fail(Code::invalid_handle, [&] { decoder.options(); });
  expect(moved.decode(request, &zero, 1, 0).empty(), "empty LZ4 block");
  fault(Fault::checksum, [&] { moved.decode({Format::lz4, 9}, &zero, 1, 0); });

  Context context;
  auto source = context.allocate(5);
  auto left = context.allocate(4);
  auto right = context.allocate(4);
  Job first{left, source, request};
  Job second{right, source, request};
  fail(Code::out_of_range, [&] { moved.command({first, second}); });
  fail(Code::invalid_argument, [&] { moved.command(std::vector<Job>{}); });
  fail(Code::out_of_range, [&] { moved.command(std::vector<Job>(513, first)); });
  options = {};
  options.output_limit = 7;
  options.block_limit = 1;
  auto limited = Decoder::software(options);
  fail(Code::out_of_range, [&] { limited.command({first, second}); });
  const Bytes identifiers{
    255, 6, 0, 0, 's', 'N', 'a', 'P', 'p', 'Y', 128, 0, 0, 0
  };
  fault(Fault::size, [&] {
    limited.decode({Format::snappy_stream}, identifiers.data(), identifiers.size(), 0);
  });
  expect(std::string(name(Kind::decompress)) == "decompress", "trace name mismatch");
  for (unsigned code = 0; code < 7; ++code) {
    expect(std::string(name(Format(code))) != "unknown", "format name missing");
    expect(std::string(name(Fault(code))) != "unknown", "fault name missing");
  }
}

void replay() {
  Context context;
  auto input = context.allocate(6);
  auto first = context.allocate(5);
  auto second = context.allocate(4);
  auto producer = context.stream();
  auto consumer = context.stream();
  auto decoder = Decoder::software();
  Graph graph;
  const auto a = graph.add(decoder.command(Job{first, input, {Format::lz4}}));
  const auto b = graph.add(decoder.command(Job{second, first, {Format::lz4}}), {a});
  auto executable = graph.instantiate();
  for (unsigned i = 0; i < 150; ++i) {
    const std::uint8_t data[] = {0x50, 0x40, 3, 2, 1, static_cast<std::uint8_t>(i)};
    producer.upload(input, data, sizeof(data));
    auto run = executable.launch(consumer);
    auto got = producer.download(second).get();
    expect(got == Bytes(data + 2, data + 6) && run.wait().ok(), "replay data mismatch");
    expect(run.ticket(a).profile().kind == Kind::decompress, "command lost its kind");
    expect(run.ticket(b).profile().bytes_written == 4, "command lost its profile");
  }
  const auto before = decoder.stats();
  std::uint8_t malformed[] = {0x50, 0x30, 3, 2, 1, 0};
  producer.upload(input, malformed, sizeof(malformed));
  auto run = executable.launch(consumer);
  expect(run.wait().status == Code::malformed_data, "missing failed graph command");
  expect(run.ticket(a).wait().ok(), "first stage failed");
  consumer.reset();
  expect(consumer.download(second).get() == Bytes({3, 2, 1, 149}), "failed stage committed");
  const auto stats = decoder.stats();
  expect(stats.attempts == 302 && stats.succeeded == before.succeeded + 1 && stats.failed == 1,
         "bad replay statistics");
}

void concurrent(const std::vector<Case>& cases) {
  constexpr std::size_t iterations = 80;
  std::array<std::thread, 6> threads;
  Decoder decoder = Decoder::software();
  std::atomic<bool> failed{false};
  for (unsigned index = 0; index < threads.size(); ++index) {
    threads[index] = std::thread([&, index] {
      try {
        for (std::size_t i = 0; i < iterations; ++i) {
          std::size_t entry = (index + i * 17) % cases.size();
          while (cases[entry].status != 0) {
            entry = (entry + 1) % cases.size();
          }
          const auto& test = cases[entry];
          auto result = decoder.decode(test.request, test.packed.data(), test.packed.size(), test.bytes);
          const auto stats = decoder.stats();
          if (result != test.expected || stats.attempts != stats.succeeded) {
            failed = true;
          }
        }
      } catch (...) {
        failed = true;
      }
    });
  }
  for (auto& thread : threads) {
    thread.join();
  }
  expect(!failed && decoder.stats().attempts == iterations * threads.size(), "concurrent decoding");
}

void boundaries() {
  auto decoder = Decoder::software();
  std::mt19937 random(260);
  for (std::size_t i = 0; i < 15000; ++i) {
    Bytes block(random() % 129);
    for (auto& byte : block) {
      byte = random() & 255;
    }
    const std::size_t bytes = random() % 192;
    const auto format = static_cast<Format>(i % 3);
    try {
      auto value = decoder.decode({format}, block.data(), block.size(), bytes);
      expect(value.size() == bytes, "incorrect bounded output length");
    } catch (const DecodeError& error) {
      expect(error.code() == Code::malformed_data, "unexpected malformed block status");
    }
  }
  const auto end = decoder.stats();
  expect(end.failed && end.attempts == 15000 && end.failed + end.succeeded == end.attempts,
         "random boundary checks");
}

} // namespace

int main(int argc, char** argv) {
  try {
    expect(argc == 3, "expected two vector files");
    auto raw = load(argv[1], true);
    auto framed = load(argv[2], false);
    auto decoder = Decoder::software();
    verify(decoder, raw, true);
    verify(decoder, framed, false);
    expect(!decoder.stats().port_cycles, "software touched a port");
    arguments();
    replay();
    concurrent(framed);
    boundaries();
    std::cout << "runtime_b2 software decode: PASS\n";
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return 1;
  }
}
