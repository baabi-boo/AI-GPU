// SPDX-License-Identifier: Apache-2.0
#include "pins.h"
#include "session.h"
#include "tmem/stream.h"

#include <bitset>
#include <vector>

namespace {

using namespace vortex::b2::tmem;

void coordinates() {
  const std::array<uint32_t, 4> periods{1, 8, 16, 32};
  for (unsigned s = 0; s < 4; ++s) {
    auto mode = static_cast<Swizzle>(s);
    std::bitset<kRows * kColumns> visited;
    for (uint32_t byte = 0; byte < kCapacity; byte += kCellBytes) {
      auto cell = cell_at(byte);
      REQUIRE(cell_offset(cell) == byte);
      auto location = locate(cell, mode);
      REQUIRE(location.bank == ((cell.column % 32) ^ (cell.row % periods[s])));
      REQUIRE(location.word == cell.row * 8 + cell.column / 64);
      REQUIRE(location.upper == bool((cell.column / 32) % 2));
      REQUIRE(unpack_address(location, mode) == cell);
      auto slot = bank_offset(location) / kCellBytes;
      REQUIRE(slot < visited.size());
      REQUIRE(!visited[slot]);
      visited.set(slot);
    }
    REQUIRE(visited.all());
  }
  check::rejects([] { cell_at(2); });
  check::rejects([] { cell_at(kCapacity); });
  check::rejects([] { locate({}, Swizzle(4)); });
  check::rejects<std::out_of_range>([] { cell_offset(Cell{128, 0}); });
  check::rejects<std::out_of_range>([] { locate(Cell{0, 512}, Swizzle::Linear); });
  check::rejects<std::out_of_range>([] { bank_offset(Location{32, 0}); });
  check::rejects<std::out_of_range>([] { unpack_address({0, 1024}, Swizzle::Linear); });
}

void profiles() {
  Cells cells;
  for (size_t lane = 0; lane < kLanes; ++lane) {
    cells[lane] = {uint16_t(lane * 4), 15};
  }
  auto result = compare(cells, 255);
  REQUIRE(result.recommendation == Swizzle::Bytes128);
  for (size_t i = 0; i < 4; ++i) {
    const auto& values = result.alternatives[i];
    REQUIRE(values.peak == (8u >> i));
    REQUIRE(values.shared_bank == (i == 3 ? 0 : 255));
    REQUIRE(values.shared_word == 0);
    REQUIRE(values.shared_cell == 0);
    REQUIRE(values.active == 8);
    REQUIRE(std::bitset<32>(values.banks).count() == (1u << i));
  }
  REQUIRE(compare(cells, 0).recommendation == Swizzle::Linear);
  cells[1] = cells[0];
  cells[2] = {0, 47};
  cells[3] = {0, 79};
  cells[4] = {0, 31};
  cells[5] = {200, 1024};
  auto mixed = compare(cells, 31).alternatives.front();
  REQUIRE(mixed.shared_bank == 15);
  REQUIRE(mixed.shared_word == 7);
  REQUIRE(mixed.shared_cell == 3);
  REQUIRE(mixed.banks == 0x80008000u);
  REQUIRE(mixed.demand[15] == 4);
  check::rejects<std::out_of_range>([&] { compare(cells, 63); });
  Mapper mapper;
  AddressBatch request;
  request.valid = 3;
  mapper.advance(request);
  request.cells[7].column = 512;
  check::rejects<std::out_of_range>([&] { mapper.advance(request); });
  REQUIRE(mapper.operations() == 2);
  REQUIRE(mapper.registered().footprint().active == 2);
}

void byte_masks() {
  const uint64_t current = 0x8765432101234567ull;
  const uint64_t update = ~current;
  for (unsigned enable = 0; enable < 256; ++enable) {
    auto data = merge_bytes(current, update, enable);
    for (unsigned byte = 0; byte < 8; ++byte) {
      auto source = enable & (1u << byte) ? update : current;
      REQUIRE(((data >> (8 * byte)) & 255) == ((source >> (8 * byte)) & 255));
    }
    for (bool upper : {false, true}) {
      uint8_t local = (enable >> (upper ? 4 : 0)) & 15;
      auto aligned = align_enable(local, upper);
      auto part = align_cell(extract_cell(update, upper), upper);
      auto changed = merge_bytes(current, part, aligned);
      REQUIRE(extract_cell(changed, upper) == extract_cell(data, upper));
      REQUIRE(extract_cell(changed, !upper) == extract_cell(current, !upper));
    }
  }
  check::rejects([] { align_enable(16, false); });
}

void bit_layout() {
  REQUIRE(unpack(0x1234, Format::Fp4, false) == 0x0001000200030004ull);
  REQUIRE(unpack(0x1234, Format::Fp4, true) == 0x0000000300000004ull);
  REQUIRE(unpack(0x553abcde, Format::Fp8, false) == 0x0055003a00bc00deull);
  REQUIRE(unpack(0x00ffffff, Format::Fp6, false) == 0x3f3f3f3full);
  REQUIRE(unpack(0x12345678, Format::BFloat, true) == 0x1234000056780000ull);
  REQUIRE(pack(0x1234abcd5678efabull, Format::BFloat, true) == 0x12345678);
  check::Random random(142);
  for (uint8_t type = 0; type < 8; ++type) {
    for (bool wide : {false, true}) {
      const std::array<unsigned, 8> widths{64, wide ? 32u : 64u, wide ? 16u : 32u,
                                           wide ? 12u : 24u, wide ? 8u : 16u, 64, 64, 64};
      auto mask = UINT64_MAX >> (64 - widths[type]);
      for (unsigned i = 0; i < 1024; ++i) {
        auto raw = pins::bits(random);
        auto lanes = unpack(raw, Format(type), wide);
        REQUIRE(pack(lanes, Format(type), wide) == (raw & mask));
        REQUIRE(pack(raw, Format(type), wide) <= mask);
      }
    }
  }
  Vector source;
  for (size_t i = 0; i < kLanes; ++i) {
    source[i] = align_cell(2 * i, false) | align_cell(2 * i + 1, true);
  }
  auto transposed = transpose_pairs(source);
  const std::array<unsigned, 16> order{0, 2, 4, 6, 1, 3, 5, 7, 8, 10, 12, 14, 9, 11, 13, 15};
  for (size_t i = 0; i < order.size(); ++i) {
    REQUIRE(extract_cell(transposed[i / 2], i % 2) == order[i]);
  }
  check::rejects([] { unpack(0, Format(9), true); });
  check::rejects([] { transform({Layout{Operation::TransposeTile}, 1, {}}); });
  check::rejects([] { column({}, 8, Layout{Operation::TransposeTile}, 0); });
}

void edge_cases() {
  Formatter machine;
  Input input;
  input.tag = 12;
  input.layout.operation = Operation::TransposeTile;
  for (size_t i = 0; i < kLanes; ++i) {
    for (size_t j = 0; j < kLanes; ++j) {
      input.lanes[j] = 0xffffffff00000000ull | (8 * i + j);
    }
    REQUIRE(machine.advance(&input, false));
    REQUIRE(!machine.valid());
    ++input.tag;
    input.layout.operation = Operation::Pack;
    input.layout.format = Format::Fp4;
    REQUIRE(!machine.advance(nullptr, false));
  }
  for (size_t i = 0; i < kLanes; ++i) {
    REQUIRE(machine.valid());
    auto held = machine.output();
    REQUIRE(!machine.advance(&input, false));
    REQUIRE(machine.output() == held);
    REQUIRE(held.tag == 12);
    for (size_t j = 0; j < kLanes; ++j) {
      REQUIRE(held.lanes[j] == j * kLanes + i);
    }
    REQUIRE(machine.operations() == (i == 7 ? 1u : 0u));
    REQUIRE(machine.advance(&input, true) == (i == 7));
  }
  REQUIRE(machine.output().tag == 20);
  REQUIRE(machine.operations() == 2);
  input.layout.operation = Operation(9);
  check::rejects([&] { machine.advance(&input, true); });
  REQUIRE(machine.valid());
  REQUIRE(machine.output().tag == 20);
  machine.reset();
  REQUIRE(!machine.busy());
  REQUIRE(machine.operations() == 0);
}

void timed(uint32_t depth) {
  vortex::b2::SimulationSession session;
  auto& platform = vortex::SimPlatform::instance();
  auto stream = TransformStream::Create("format", depth);
  auto mapper = MapStream::Create("locations", depth);
  platform.reset();
  check::Random random(5678 + depth);
  std::vector<Input> inputs;
  std::vector<Output> expected;
  std::vector<AddressBatch> batch;
  uint32_t active = 0;
  uint32_t commands = 500;
  for (uint32_t i = 0; i < commands; ++i) {
    Input input;
    input.tag = random.next();
    input.layout = {Operation(random.next() & 7), Format(random.next() & 7), i % 11 == 0, bool(i & 1)};
    Tile tile;
    size_t count = input.layout.tiled() ? 8 : 1;
    for (size_t row = 0; row < count; ++row) {
      AddressBatch request;
      request.valid = random.next();
      active += std::bitset<8>(request.valid).count();
      request.mode = Swizzle(i % 4);
      for (size_t j = 0; j < kLanes; ++j) {
        input.lanes[j] = pins::bits(random);
        tile[row][j] = uint32_t(input.lanes[j]);
        request.cells[j] = cell_at(random.next() % (kCapacity / kCellBytes) * kCellBytes);
      }
      batch.push_back(request);
      inputs.push_back(input);
    }
    for (size_t j = 0; j < count; ++j) {
      expected.push_back(count == 1 ? transform(input) : column(tile, j, input.layout, input.tag));
    }
  }
  size_t offered = 0;
  size_t mapped = 0;
  size_t got = 0;
  size_t resolved = 0;
  unsigned deadline = 100000;
  for (unsigned cycle = 0; cycle < deadline; ++cycle) {
    if (offered < inputs.size() && stream->requests.try_send(inputs[offered])) {
      ++offered;
    }
    if (mapped < batch.size() && mapper->requests.try_send(batch[mapped])) {
      ++mapped;
    }
    if (cycle % 37 < 16 && !stream->results.empty()) {
      REQUIRE(got < expected.size());
      REQUIRE(stream->results.peek() == expected[got]);
      ++got;
      stream->results.pop();
    }
    if (cycle % 59 < 21 && !mapper->results.empty()) {
      REQUIRE(resolved < batch.size());
      auto result = Mapper::evaluate(batch[resolved]);
      REQUIRE(result.physical == mapper->results.peek().physical);
      REQUIRE(result.inverse == mapper->results.peek().inverse);
      REQUIRE(result.valid == mapper->results.peek().valid);
      ++resolved;
      mapper->results.pop();
    }
    if (got == expected.size() && resolved == batch.size() &&
        !stream->view().busy() && !mapper->occupied() && platform.idle()) {
      break;
    }
    platform.tick();
  }
  REQUIRE(got == expected.size());
  REQUIRE(resolved == batch.size());
  REQUIRE(platform.idle());
  REQUIRE(stream->view().operations() == commands);
  REQUIRE(mapper->view().operations() == active);
  for (auto stats : {stream->activity(), mapper->activity()}) {
    REQUIRE(stats.accepted == inputs.size());
    REQUIRE(stats.delivered == inputs.size());
    REQUIRE(stats.held_input > 0);
    REQUIRE(stats.held_output > 0);
    REQUIRE(stats.occupied > 0);
    REQUIRE(stats.cycles < deadline);
  }
  Input start;
  start.layout.tile = true;
  stream->requests.send(start);
  for (int i = 0; i < 4; ++i) {
    platform.tick();
  }
  REQUIRE(stream->view().busy());
  platform.reset();
  REQUIRE(!stream->view().busy());
  REQUIRE(mapper->activity().accepted == 0);
}

} // namespace

int main() {
  return check::run("Tensor memory layout", [] {
    coordinates();
    profiles();
    byte_masks();
    bit_layout();
    edge_cases();
    for (uint32_t depth : {1, 2, 7}) {
      timed(depth);
    }
  });
}
