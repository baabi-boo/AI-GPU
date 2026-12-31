// SPDX-License-Identifier: Apache-2.0
#include "protection.h"

namespace vortex::b2::noc {

namespace {

// Check rows in increasing parity-bit order from the NoC package.
constexpr std::array<uint64_t, 8> checks = {{
    0xff000000001fffffULL,
    0xff00000fffe0003fULL,
    0xff003ff003e007c1ULL,
    0x0f0fc0f03c207842ULL,
    0x7171c711c4438884ULL,
    0x92b65926488c9108ULL,
    0xa4daaa4a91152210ULL,
    0x48ed348d221a4420ULL
}};

constexpr uint8_t odd(uint64_t value) {
  value ^= value >> 32;
  value ^= value >> 16;
  value ^= value >> 8;
  value ^= value >> 4;
  return (0x6996u >> (value & 15)) & 1;
}

constexpr uint8_t signature(uint64_t value) {
  uint8_t result = 0;
  for (size_t i = 0; i < checks.size(); ++i) {
    result |= odd(value & checks[i]) << i;
  }
  return result;
}

constexpr auto locations() {
  std::array<uint8_t, 256> positions{};
  for (uint8_t bit = 0; bit < 64; ++bit) {
    positions[signature(uint64_t{1} << bit)] = bit + 1;
  }
  return positions;
}

constexpr auto table = locations();

uint64_t word(const Block& bytes, size_t lane) {
  uint64_t result = 0;
  for (size_t i = 0; i < 8; ++i) {
    result |= uint64_t{bytes[lane * 8 + i]} << (8 * i);
  }
  return result;
}

void flip(Block& bytes, size_t lane, unsigned bit) {
  bytes[lane * 8 + bit / 8] ^= 1u << (bit % 8);
}

struct Codes {
  Lanes parity{};
  uint8_t tag = 0;
  uint8_t folded = 0;
  bool short_payload = true;

  explicit Codes(const Block& bytes) {
    for (size_t i = 0; i < 8; ++i) {
      auto lane = word(bytes, i);
      if (i && lane) {
        short_payload = false;
      }
      parity[i] = signature(lane);
      folded ^= parity[i];
      if (odd(lane)) {
        tag ^= 8 | i;
      }
    }
  }
};

struct Match {
  bool check;
  bool data;
  bool corrected;
  bool uncorrectable;
  uint8_t bit;

  explicit Match(uint8_t syndrome, uint8_t skip = 0)
      : check(syndrome && !(syndrome & (syndrome - 1)))
      , data(table[syndrome] > skip)
      , corrected(check || data)
      , uncorrectable(syndrome && !corrected)
      , bit(data ? table[syndrome] - 1 : 0) {}
};

void inject(Encoded& result, uint8_t mask) {
  result.injected = true;
  unsigned weight = 0;
  for (auto bits = mask; bits; bits &= bits - 1) {
    ++weight;
  }
  auto& flit = result.flit;
  if (weight <= 2) {
    flit.payload[0] ^= mask;
    result.multiple = weight == 2;
    return;
  }
  unsigned lane = mask >> 5;
  unsigned mode = (mask >> 3) & 3;
  unsigned bit = mask & 7;
  if (mode < 2) {
    flip(flit.payload, lane, bit);
    if (mode == 1) {
      flip(flit.payload, lane, bit ^ 1);
      result.multiple = true;
    }
  } else if (mode == 2) {
    uint64_t body = flit.header.body() ^ (1u << bit);
    if (lane & 1) {
      body ^= 1u << (bit + 8);
      result.multiple = true;
    }
    flit.header = Header::unpack(body, flit.header.parity);
  } else {
    flit.parity ^= mask;
    result.sideband[0] ^= mask;
    result.multiple = true;
  }
}

void full(Decoded& result, const Match& header, const Match& folded) {
  bool corrected = false;
  bool uncorrectable = false;
  unsigned last_bit = 0;
  unsigned last_lane = 0;
  for (size_t i = 0; i < 8; ++i) {
    Match lane(result.syndromes[i]);
    corrected |= lane.corrected;
    uncorrectable |= lane.uncorrectable;
    if (lane.corrected) {
      last_lane = i;
      if (lane.data) {
        last_bit = lane.bit;
        flip(result.flit.payload, i, lane.bit);
      }
    }
  }
  if (folded.check && !corrected && !uncorrectable) {
    result.flit.parity ^= result.folded;
  }
  if (corrected) {
    result.location = 64 * last_lane + last_bit;
  }
  result.corrected = (corrected || header.corrected || folded.check)
                  && !uncorrectable && !header.uncorrectable;
  result.uncorrectable = uncorrectable || header.uncorrectable
                      || (folded.uncorrectable && !corrected && !uncorrectable);
}

void compact(Decoded& result, const Match& header, const Match& folded, unsigned lane_check) {
  bool mismatch = lane_check != 0;
  if (folded.data) {
    if (lane_check & 8) {
      unsigned lane = lane_check & 7;
      flip(result.flit.payload, lane, folded.bit);
      result.location = 64 * lane + folded.bit;
      mismatch = false;
    } else {
      mismatch = true;
    }
  } else if (folded.check && !mismatch) {
    result.flit.parity ^= result.folded;
  }
  result.uncorrectable = header.uncorrectable || folded.uncorrectable || mismatch;
  result.corrected = (header.corrected || folded.corrected) && !result.uncorrectable;
}

void aggregate(Decoded& result, const Match& header, const Match& folded, bool short_payload) {
  bool ambiguous = folded.data && !short_payload;
  if (ambiguous) {
    result.location = header.corrected ? 512 + (header.data ? header.bit - 3 : 0) : 0;
  } else if (folded.data) {
    flip(result.flit.payload, 0, folded.bit);
  } else if (folded.check) {
    result.flit.parity ^= result.folded;
  }
  result.uncorrectable = header.uncorrectable || folded.uncorrectable || ambiguous;
  result.corrected = (header.corrected || folded.corrected) && !result.uncorrectable;
}

} // namespace

uint8_t parity(uint64_t word) {
  return signature(word);
}

void stamp(Flit& flit) {
  flit.header.parity = parity(flit.header.body() << 3);
  flit.parity = parity(word(flit.payload, 0));
}

Encoded encode(const Flit& flit, uint8_t injection) {
  Codes data(flit.payload);
  Encoded result{flit, data.parity};
  auto& header = result.flit.header;
  if (!header.multicast && !header.receivers) {
    header.receivers = 0xa550u | data.tag;
  }
  header.parity = parity(header.body() << 3);
  result.flit.parity = data.folded;
  if (injection) {
    inject(result, injection);
  }
  return result;
}

Decoded decode(const Flit& flit, const std::optional<Lanes>& lanes) {
  Decoded result{flit};
  Codes data(flit.payload);
  for (size_t i = 0; i < 8; ++i) {
    result.syndromes[i] = lanes ? data.parity[i] ^ (*lanes)[i] : 0;
  }
  uint64_t body = flit.header.body();
  result.header = parity(body << 3) ^ flit.header.parity;
  result.folded = data.folded ^ flit.parity;
  Match header(result.header, 3);
  Match folded(result.folded);
  auto& corrected = result.flit.header;
  if (header.check) {
    corrected.parity ^= result.header;
  } else if (header.data) {
    body ^= uint64_t{1} << (header.bit - 3);
    corrected = Header::unpack(body, corrected.parity);
  }
  if (folded.corrected) {
    result.location = folded.bit;
  } else if (header.corrected) {
    result.location = 512 + (header.data ? header.bit - 3 : 0);
  }
  bool tagged = !corrected.multicast && (corrected.receivers >> 4) == 0xa55;
  unsigned lane_check = (corrected.receivers & 15) ^ data.tag;
  if (lanes) {
    // With no correcting lane the locator still consults the compact
    // tag, even if lane syndromes have already classified the error.
    if (tagged && folded.data && (lane_check & 8)) {
      result.location = 64 * (lane_check & 7) + folded.bit;
    }
    full(result, header, folded);
  } else if (tagged) {
    compact(result, header, folded, lane_check);
  } else {
    aggregate(result, header, folded, data.short_payload);
  }
  if (tagged) {
    corrected.receivers = 0;
  }
  corrected.poison |= result.uncorrectable;
  return result;
}

} // namespace vortex::b2::noc
