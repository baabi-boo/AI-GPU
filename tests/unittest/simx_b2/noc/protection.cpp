// SPDX-License-Identifier: Apache-2.0
#include "wires.h"
#include "VEnc.h"
#include "VDec.h"

namespace wires {

namespace {

uint64_t sideband(const Lanes& bytes) {
  uint64_t result = 0;
  for (size_t i = 0; i < bytes.size(); ++i) {
    result |= uint64_t{bytes[i]} << (8 * i);
  }
  return result;
}

class Codec {
public:
  Codec() {
    check::reset(enc_);
    check::reset(dec_);
  }

  Encoded forward(const Flit& value, uint8_t selector) {
    auto expected = encode(value, selector);
    drive(enc_.flit_in, pack(value));
    enc_.ecc_inj_en = 1;
    enc_.ecc_inj_mask = selector;
    enc_.eval();
    compare(enc_.flit_out, pack(expected.flit));
    REQUIRE(enc_.lane_parity_out == sideband(expected.sideband));
    REQUIRE(enc_.hdr_ecc_out == expected.flit.header.parity);
    REQUIRE(enc_.inj_active_out == expected.injected);
    REQUIRE(enc_.inj_double_out == expected.multiple);
    REQUIRE(enc_.enc_flit_cnt_out == encoded_);
    REQUIRE(enc_.enc_inj_cnt_out == injected_);
    check::edge(enc_);
    ++encoded_;
    injected_ += selector != 0;
    return expected;
  }

  void reverse(const Flit& packet, const std::optional<Lanes>& lanes) {
    ++check::cycle;
    auto expected = decode(packet, lanes);
    drive(dec_.flit_in, pack(packet));
    dec_.lane_par_valid = lanes.has_value();
    dec_.lane_parity_in = lanes ? sideband(*lanes) : 0;
    dec_.eval();
    compare(dec_.flit_out, pack(expected.flit));
    REQUIRE(dec_.data_syndrome_out == expected.folded);
    REQUIRE(dec_.hdr_syndrome_out == expected.header);
    REQUIRE(dec_.lane_syndrome_out == sideband(expected.syndromes));
    REQUIRE(dec_.ce_pulse == expected.corrected);
    REQUIRE(dec_.ue_pulse == expected.uncorrectable);
    REQUIRE(dec_.ce_count == correctable_);
    REQUIRE(dec_.ue_count == uncorrectable_);
    REQUIRE(dec_.ue_alert == (uncorrectable_ || expected.uncorrectable));
    REQUIRE(dec_.err_bit_loc_out == expected.location);
    check::edge(dec_);
    correctable_ += expected.corrected;
    uncorrectable_ += expected.uncorrectable;
  }

private:
  VEnc enc_;
  VDec dec_;
  uint32_t encoded_ = 0;
  uint32_t injected_ = 0;
  uint32_t correctable_ = 0;
  uint32_t uncorrectable_ = 0;
};

Flit toggle(const Flit& value, unsigned bit) {
  auto wire = pack(value);
  wire.put(bit, 1, !wire.get(bit, 1));
  return *unpack(wire);
}

} // namespace

void protection() {
  Codec codec;
  check::Random rng(0x8d61);
  check::cycle = 0;
  auto value = flit(rng);
  value.header.multicast = false;
  value.header.receivers = 0;
  auto clean = codec.forward(value, 0);
  for (size_t i = 0; i < Frame::bits - 1; ++i) {
    auto altered = toggle(clean.flit, i);
    codec.reverse(altered, std::nullopt);
    codec.reverse(altered, clean.sideband);
  }
  for (size_t i = 0; i < 64; ++i) {
    auto altered = clean.sideband;
    altered[i / 8] ^= 1u << (i % 8);
    codec.reverse(clean.flit, altered);
  }
  for (size_t i = 0; i < 8192; ++i) {
    value = flit(rng);
    if (i % 2 == 0) {
      value.header.multicast = false;
      value.header.receivers = 0;
    }
    if (i % 5 == 0) {
      std::fill(value.payload.begin() + 8, value.payload.end(), 0);
    }
    auto sent = codec.forward(value, i / 3);
    if (i % 3 == 2) {
      sent.flit = toggle(sent.flit, rng.next() % 589);
      sent.sideband[rng.next() % 8] ^= 1;
    }
    codec.reverse(sent.flit, std::nullopt);
    codec.reverse(sent.flit, sent.sideband);
  }
  std::cout << "ECC compared 8,193 encoded flits and " << check::cycle << " decodes\n";
}

} // namespace wires
