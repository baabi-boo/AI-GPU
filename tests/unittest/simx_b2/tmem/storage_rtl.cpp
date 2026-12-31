// SPDX-License-Identifier: Apache-2.0
#include "pins.h"
#include "tmem/checked.h"

#include <VTDecoder.h>
#include <VTDecoderReg.h>
#include <VTEncoder.h>
#include <VTEncoderReg.h>
#include <VTSram.h>

namespace {

using namespace vortex::b2::tmem;

template <class Wire>
void drive(Wire& wire, Word value) {
  wire[0] = uint32_t(value.data);
  wire[1] = uint32_t(value.data >> 32);
  wire[2] = value.parity;
}

template <class Wire>
void compare(const Wire& wire, Word value) {
  REQUIRE(wire[0] == uint32_t(value.data));
  REQUIRE(wire[1] == uint32_t(value.data >> 32));
  REQUIRE(wire[2] == value.parity);
}

template <class Top>
void check_encode(const Top& dut, const Encoded& reference) {
  REQUIRE(bool(dut.valid_out) == reference.valid);
  REQUIRE(bool(dut.inj_active_out) == reference.injected);
  REQUIRE(dut.parity_out == reference.word.parity);
  compare(dut.codeword_out, reference.word);
}

template <class Top>
void check_decode(const Top& dut, const Decoded& reference) {
  REQUIRE(bool(dut.valid_out) == reference.valid);
  REQUIRE(dut.data_out == reference.word.data);
  REQUIRE(dut.parity_out == reference.word.parity);
  REQUIRE(dut.syndrome_out == reference.syndrome);
  REQUIRE(bool(dut.ce_out) == reference.corrected());
  REQUIRE(bool(dut.ue_out) == reference.uncorrectable());
  REQUIRE(bool(dut.err_in_parity_out) == reference.parity_only());
  REQUIRE(dut.err_bit_idx_out == reference.index);
  compare(dut.codeword_out, reference.word);
}

template <class Top>
void send_data(Top& dut, bool reset, uint64_t data, Injection injection, bool valid) {
  dut.reset = reset;
  dut.data_in = data;
  dut.valid_in = valid;
  dut.fault_inj_en = injection.enabled;
  drive(dut.fault_inj_mask, injection.mask);
  dut.eval();
}

template <class Top>
void send_word(Top& dut, bool reset, Word code, bool valid) {
  dut.reset = reset;
  dut.valid_in = valid;
  drive(dut.codeword_in, code);
  dut.eval();
}

class Codec {
public:
  Codec() {
    check::reset(enc_);
    check::reset(enc_reg_);
    check::reset(dec_);
    check::reset(dec_reg_);
  }

  void edge(uint64_t data, Injection injection, bool valid = true, bool reset = false) {
    auto encoded = encode(data, injection, valid);
    auto decoded = decode(encoded.word, valid);
    send_data(enc_, reset, data, injection, valid);
    send_data(enc_reg_, reset, data, injection, valid);
    send_word(dec_, reset, encoded.word, valid);
    send_word(dec_reg_, reset, encoded.word, valid);
    check_encode(enc_, encoded);
    check_encode(enc_reg_, prior_enc_);
    check_decode(dec_, decoded);
    check_decode(dec_reg_, prior_dec_);
    check::edge(enc_);
    check::edge(enc_reg_);
    check::edge(dec_);
    check::edge(dec_reg_);
    prior_enc_ = reset ? Encoded{} : encoded;
    prior_dec_ = reset ? Decoded{} : decoded;
    check_encode(enc_reg_, prior_enc_);
    check_decode(dec_reg_, prior_dec_);
    ++check::cycle;
  }

  void finish() {
    enc_.final();
    enc_reg_.final();
    dec_.final();
    dec_reg_.final();
  }

private:
  VTEncoder enc_;
  VTEncoderReg enc_reg_;
  VTDecoder dec_;
  VTDecoderReg dec_reg_;
  Encoded prior_enc_;
  Decoded prior_dec_;
};

void coding() {
  Codec codec;
  check::Random random(88343);
  for (size_t bit = 0; bit < kDataBits; ++bit) {
    codec.edge(uint64_t(1) << bit, {});
  }
  for (size_t bit = 0; bit < kCodeBits; ++bit) {
    auto first = Word::bit(bit);
    codec.edge(pins::bits(random), {true, first});
    for (size_t other = bit + 1; other < kCodeBits; ++other) {
      codec.edge(pins::bits(random), {true, first ^ Word::bit(other)});
    }
  }
  for (unsigned value = 0; value < 256; ++value) {
    Injection injection{true, {0, uint8_t(value)}};
    codec.edge(pins::bits(random), injection, true);
    codec.edge(pins::bits(random), injection, false);
  }
  for (size_t i = 0; i < 25000; ++i) {
    Word mask{pins::bits(random), uint8_t(random.next())};
    codec.edge(pins::bits(random), {bool(i & 1), mask}, i % 3 != 1, i % 127 == 0);
  }
  codec.finish();
}

class Storage {
public:
  Storage() {
    check::reset(dut_);
    model_.reset();
  }

  BankView edge(const BankRequest& request, bool reset = false) {
    dut_.reset = reset;
    dut_.bank_pwr_on = request.powered;
    dut_.rd_a_valid = request.a.valid;
    dut_.rd_a_addr = request.a.address;
    dut_.rd_b_valid = request.b.valid;
    dut_.rd_b_addr = request.b.address;
    dut_.wr_valid = request.write.valid;
    dut_.wr_addr = request.write.address;
    dut_.wr_data = request.write.data;
    dut_.wr_be = request.write.enable;
    dut_.ecc_inj_en = request.write.injection.enabled;
    drive(dut_.ecc_inj_mask, request.write.injection.mask);
    dut_.scrub_req_addr = request.scrub.address;
    dut_.scrub_req_valid = request.scrub.valid;
    dut_.eval();
    outputs(model_.advance(request, reset));
    check::edge(dut_);
    auto view = model_.observe(request);
    outputs(view);
    ++check::cycle;
    return view;
  }

  void finish() {
    dut_.final();
  }

private:
  VTSram dut_;
  Bank model_;

  void outputs(const BankView& view) const {
    REQUIRE(bool(dut_.rd_a_rsp_valid) == view.a.valid);
    REQUIRE(bool(dut_.rd_a_ecc_ce) == view.a.corrected());
    REQUIRE(bool(dut_.rd_a_ecc_ue) == view.a.uncorrectable());
    REQUIRE(dut_.rd_a_rsp_data == view.a.word.data);
    REQUIRE(dut_.rd_a_syndrome == view.a.syndrome);
    REQUIRE(bool(dut_.rd_b_rsp_valid) == view.b.valid);
    REQUIRE(bool(dut_.rd_b_ecc_ce) == view.b.corrected());
    REQUIRE(bool(dut_.rd_b_ecc_ue) == view.b.uncorrectable());
    REQUIRE(dut_.rd_b_rsp_data == view.b.word.data);
    REQUIRE(dut_.rd_b_syndrome == view.b.syndrome);
    REQUIRE(bool(dut_.wr_ready) == view.write_ready);
    REQUIRE(bool(dut_.scrub_req_ready) == view.scrub_ready);
    REQUIRE(bool(dut_.scrub_rsp_valid) == view.scrub_valid);
    REQUIRE(bool(dut_.scrub_rsp_ce) == (view.scrub_valid && view.auxiliary.corrected()));
    REQUIRE(bool(dut_.scrub_rsp_ue) == (view.scrub_valid && view.auxiliary.uncorrectable()));
    REQUIRE(dut_.scrub_rsp_syndrome == view.auxiliary.syndrome);
    REQUIRE(bool(dut_.scrub_wb_issued) == view.repairing());
    REQUIRE(bool(dut_.rmw_active) == view.merge_active);
    REQUIRE(bool(dut_.rmw_commit_valid) == view.merge_active);
    REQUIRE(dut_.rmw_addr == view.merge_address);
    REQUIRE(dut_.rmw_merged_data == view.merged_data);
    REQUIRE(dut_.rmw_count_out == view.merges);
  }
};

void scrub_races(Storage& bank) {
  for (size_t bit = 0; bit < kCodeBits; ++bit) {
    for (unsigned timing = 0; timing < 6; ++timing) {
      BankRequest request;
      request.write = {true, 13, 0xf7e6d5c4b3a20100ULL, 255, {true, Word::bit(bit)}};
      request.a = {true, 13};
      request.b = {true, 13};
      bank.edge(request);
      request.b.valid = false;
      request.write.valid = false;
      request.scrub = {true, 13};
      bank.edge(request);
      request.scrub.valid = false;
      request.write = {true, 13, 1, uint8_t(timing & 1 ? 255 : 5)};
      if (timing >= 2) {
        bank.edge({});
      }
      if (timing >= 4) {
        request.write.address = 17;
      }
      bank.edge(request);
      request.write.valid = false;
      request.b = {true, 17};
      bank.edge(request);
      bank.edge(request);
      bank.edge(request);
    }
  }
}

void merge_from_bad_word(Storage& bank) {
  BankRequest request;
  request.a = {true, 7};
  request.write = {true, 7, 0, 255, {true, {0x0300000000000000ULL, 0}}};
  auto first = bank.edge(request);
  REQUIRE(first.a.uncorrectable());
  request.write = {true, 7, 0x5a, 1};
  auto merging = bank.edge(request);
  REQUIRE(merging.merge_active);
  REQUIRE(merging.auxiliary.uncorrectable());
  REQUIRE(merging.merged_data == 0x030000000000005aULL);
  request.write.valid = false;
  auto after = bank.edge(request);
  REQUIRE(after.a.valid);
  REQUIRE(after.a.word.data == 0x030000000000005aULL);
  REQUIRE(after.a.syndrome == 0);
  REQUIRE(!after.a.uncorrectable());
  auto reread = bank.edge(request);
  REQUIRE(reread.a.valid && reread.a.word.data == after.a.word.data);
  REQUIRE(reread.a.syndrome == 0);
}

void guarded_workload(Storage& bank) {
  CheckedBank guard;
  check::Random random(40056);
  bank.edge({}, true);
  guard.reset();
  size_t rejected = 0;
  size_t repaired = 0;
  for (uint64_t tag = 0; tag < 16000; ++tag) {
    Command input;
    input.tag = tag;
    input.address = random.next() % 4;
    input.data = pins::bits(random);
    unsigned choice = random.next() % 8;
    if (choice < 5) {
      input.access = Access::Store;
      input.enable = choice < 2 ? 0xff : uint8_t(random.next());
      input.injection = {choice != 1, Word::bit(random.next() % kCodeBits)};
      if (choice == 0 && random.next() % 2) {
        input.injection.mask = input.injection.mask ^ Word::bit(random.next() % kCodeBits);
      }
    } else if (choice == 5) {
      input.access = Access::Scrub;
    }
    const auto prior = guard.bank().raw(input.address);
    bool issued = false;
    for (unsigned cycle = 0; cycle < 48; ++cycle) {
      auto edge = guard.advance(issued ? nullptr : &input, random.next() % 4 != 0);
      auto actual = bank.edge(edge.request);
      auto expected = guard.bank().observe(edge.request);
      REQUIRE(actual.a.word == expected.a.word);
      REQUIRE(actual.auxiliary.word == expected.auxiliary.word);
      REQUIRE(actual.merge_active == expected.merge_active);
      REQUIRE(actual.scrub_valid == expected.scrub_valid);
      issued |= edge.accepted;
      if (issued && guard.valid()) {
        break;
      }
    }
    REQUIRE(issued && guard.valid());
    REQUIRE(guard.result().tag == tag);
    if (guard.result().failed() && input.access == Access::Store) {
      ++rejected;
      REQUIRE(!guard.result().written);
      REQUIRE(guard.bank().raw(input.address) == prior);
    }
    if (guard.result().written && input.access == Access::Scrub) {
      ++repaired;
      REQUIRE(syndrome(guard.bank().raw(input.address)) == 0);
    }
  }
  REQUIRE(rejected > 100);
  REQUIRE(repaired > 100);
  std::cout << "Rejected unsafe merges: " << rejected << "\nScrub repairs: " << repaired << "\n";
}

void storage() {
  Storage bank;
  check::Random rng(966377);
  merge_from_bad_word(bank);
  scrub_races(bank);
  for (uint16_t address = 0; address < kDepth; ++address) {
    BankRequest request;
    request.write = {true, address, pins::bits(rng)};
    bank.edge(request);
    request.write.data = pins::bits(rng);
    request.write.enable = uint8_t(address);
    request.a = {true, address};
    bank.edge(request);
    request.write.valid = false;
    request.b = {true, address};
    bank.edge(request);
  }
  for (size_t i = 0; i < 120000; ++i) {
    BankRequest request;
    auto address = [&]() -> uint16_t {
      return rng.next() % (i % 4 ? 7 : kDepth);
    };
    request.powered = rng.next() % 9 != 0;
    request.a = {bool(rng.next() & 1), address()};
    request.b = {bool(rng.next() & 1), address()};
    request.scrub = {bool(rng.next() & 1), address()};
    request.write = {bool(rng.next() & 1), address(), pins::bits(rng)};
    if (rng.next() & 1) {
      request.write.enable = rng.next();
    }
    auto mask = Word::bit(rng.next() % kCodeBits);
    if (rng.next() % 3 == 0) {
      mask = mask ^ Word::bit(rng.next() % kCodeBits);
    }
    request.write.injection = {bool(rng.next() & 1), mask};
    bank.edge(request, i % 2579 == 63);
  }
  bank.edge({});
  bank.edge({});
  for (uint16_t i = 0; i < kDepth; i += 2) {
    BankRequest request;
    request.a = {true, i};
    request.b = {true, uint16_t(i + 1)};
    bank.edge(request);
  }
  bank.edge({});
  guarded_workload(bank);
  bank.finish();
}

} // namespace

int main() {
  return check::run("Tensor memory storage differential", [] {
    coding();
    auto codec_edges = check::cycle;
    storage();
    std::cout << "Encoder/decoder edges: " << codec_edges
              << "\nBank edges: " << check::cycle - codec_edges << "\n";
  });
}
