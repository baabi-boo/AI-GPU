// SPDX-License-Identifier: Apache-2.0
#include "pins.h"
#include "tmem/formatter.h"
#include "tmem/mapper.h"

#include <VTAddress.h>
#include <VTLayout.h>

namespace {

using namespace vortex::b2::tmem;

void inputs(VTAddress& dut, const AddressBatch& batch) {
  dut.valid_in = batch.valid;
  dut.swizzle_mode = uint8_t(batch.mode);
  dut.inv_enable = batch.invert;
  dut.row_in = 0;
  dut.inv_bank_in = 0;
  dut.inv_half_in = 0;
  pins::Fields<72> columns;
  pins::Fields<80> words;
  for (size_t lane = 0; lane < kLanes; ++lane) {
    dut.row_in |= uint64_t(batch.cells[lane].row) << (7 * lane);
    columns.put(9 * lane, 9, batch.cells[lane].column);
    dut.inv_bank_in |= uint64_t(batch.physical[lane].bank) << (5 * lane);
    words.put(10 * lane, 10, batch.physical[lane].word);
    dut.inv_half_in |= unsigned(batch.physical[lane].upper) << lane;
  }
  pins::drive(dut.col_in, columns);
  pins::drive(dut.inv_word_in, words);
}

void outputs(VTAddress& dut, const Mapped& expected, uint32_t count) {
  REQUIRE(dut.valid_out == expected.valid);
  REQUIRE(dut.bijection_ok_out == expected.bijective);
  REQUIRE(dut.addr_oob_out == 0);
  REQUIRE(dut.swizzle_ops_count == count);
  auto columns = pins::read<72>(dut.inv_col_out);
  auto words = pins::read<80>(dut.word_addr_out);
  for (size_t lane = 0; lane < kLanes; ++lane) {
    REQUIRE(((dut.bank_id_out >> (5 * lane)) & 31) == expected.physical[lane].bank);
    REQUIRE(words.get(10 * lane, 10) == expected.physical[lane].word);
    REQUIRE(((dut.half_sel_out >> lane) & 1) == expected.physical[lane].upper);
    REQUIRE(((dut.inv_row_out >> (7 * lane)) & 127) == expected.inverse[lane].row);
    REQUIRE(columns.get(9 * lane, 9) == expected.inverse[lane].column);
  }
}

void mapping() {
  VTAddress dut;
  Mapper model;
  check::reset(dut);
  check::Random rng(14573);
  AddressBatch batch;
  for (unsigned mode = 0; mode < 4; ++mode) {
    batch.mode = static_cast<Swizzle>(mode);
    for (size_t base = 0; base < kRows * kColumns; base += kLanes) {
      batch.valid = rng.next();
      batch.invert = bool((base / kLanes) % 2);
      for (size_t lane = 0; lane < kLanes; ++lane) {
        size_t index = base + lane;
        batch.cells[lane] = {uint16_t(index / kColumns), uint16_t(index % kColumns)};
        batch.physical[lane] = {uint16_t(rng.next() % kBanks), uint16_t(rng.next() % kDepth),
                                bool(rng.next() & 1)};
      }
      inputs(dut, batch);
      dut.pipe_en = 1;
      dut.eval();
      outputs(dut, model.registered(), model.operations());
      dut.pipe_en = 0;
      dut.eval();
      outputs(dut, Mapper::evaluate(batch), model.operations());
      dut.reset = (base / kLanes) % 1151 == 47;
      dut.pipe_en = 1;
      check::edge(dut);
      if (dut.reset) {
        model.reset();
      } else {
        model.advance(batch);
      }
      outputs(dut, model.registered(), model.operations());
      dut.reset = 0;
      ++check::cycle;
    }
  }
  dut.final();
}

class LayoutPair {
public:
  LayoutPair() {
    check::reset(dut_);
  }

  bool edge(const Input* input, bool ready, bool reset = false) {
    dut_.in_valid = input != nullptr;
    if (input) {
      dut_.xform_mode = uint8_t(input->layout.operation);
      dut_.elem_fmt = uint8_t(input->layout.format);
      dut_.tile_8x8_mode = input->layout.tile;
      dut_.unpack_to_32b = input->layout.wide;
      dut_.in_tag = input->tag;
      for (size_t lane = 0; lane < kLanes; ++lane) {
        dut_.in_data[2 * lane] = uint32_t(input->lanes[lane]);
        dut_.in_data[2 * lane + 1] = uint32_t(input->lanes[lane] >> 32);
      }
    }
    dut_.reset = reset;
    dut_.out_ready = ready;
    dut_.eval();
    check_outputs();
    bool accept = dut_.in_valid && dut_.in_ready;
    check::edge(dut_);
    if (reset) {
      model_.reset();
    } else {
      REQUIRE(model_.advance(input, ready) == accept);
    }
    check_outputs();
    ++check::cycle;
    return accept;
  }

  void finish() {
    for (unsigned i = 0; i < 10; ++i) {
      edge(nullptr, true);
    }
    REQUIRE(model_.phase() != Formatter::Phase::Drain);
    dut_.final();
  }

private:
  VTLayout dut_;
  Formatter model_;

  void check_outputs() {
    REQUIRE(bool(dut_.in_ready) == (!dut_.reset && model_.ready(dut_.out_ready)));
    REQUIRE(bool(dut_.out_valid) == model_.valid());
    REQUIRE(dut_.out_tag == model_.output().tag);
    REQUIRE(dut_.xform_ops_out == model_.operations());
    for (size_t lane = 0; lane < kLanes; ++lane) {
      REQUIRE(dut_.out_data[2 * lane] == uint32_t(model_.output().lanes[lane]));
      REQUIRE(dut_.out_data[2 * lane + 1] == uint32_t(model_.output().lanes[lane] >> 32));
    }
  }
};

void layouts() {
  LayoutPair pair;
  Input input;
  check::Random rng(984273);
  for (unsigned descriptor = 0; descriptor < 256; ++descriptor) {
    input.layout = {static_cast<Operation>(descriptor & 7), static_cast<Format>((descriptor >> 3) & 7),
                    bool(descriptor & 64), bool(descriptor & 128)};
    size_t rows = input.layout.tiled() ? 8 : 1;
    for (size_t i = 0; i < rows; ++i) {
      input.tag = rng.next();
      for (auto& element : input.lanes) {
        element = pins::bits(rng);
      }
      while (!pair.edge(&input, true)) {
        REQUIRE(check::cycle < 50000);
      }
    }
  }
  for (uint32_t i = 0; i < 100000; ++i) {
    if (i % 1009 == 103) {
      pair.edge(nullptr, false, true);
      continue;
    }
    input.layout = {static_cast<Operation>(rng.next() & 7), static_cast<Format>(rng.next() & 7),
                    !(rng.next() % 7), bool(rng.next() & 1)};
    input.tag = rng.next();
    for (auto& element : input.lanes) {
      element = pins::bits(rng);
    }
    auto request = rng.next() % 4 ? &input : nullptr;
    while (!pair.edge(request, rng.next() % 5 > 1) && request) {
      REQUIRE(check::cycle < 600000);
    }
  }
  pair.finish();
}

} // namespace

int main() {
  return check::run("Tensor memory layout differential", [] {
    mapping();
    std::cout << "Address edges: " << check::cycle << "\n";
    auto previous = check::cycle;
    layouts();
    std::cout << "Transform edges: " << check::cycle - previous << "\n";
  });
}
