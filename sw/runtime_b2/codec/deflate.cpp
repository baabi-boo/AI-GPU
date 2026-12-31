// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::codec::impl {
namespace {

// Consume only bytes containing requested bits, leaving at most the unused
// part of the current byte. This also detects extra input at end-of-stream.
class Bits final {
public:
  explicit Bits(Input input)
      : input_(input) {}

  std::uint32_t take(unsigned width) {
    while (available_ < width) {
      bits_ |= std::uint32_t(input_.pop()) << available_;
      available_ += 8;
    }
    const auto result = bits_ & ((std::uint32_t(1) << width) - 1);
    bits_ >>= width;
    available_ -= width;
    return result;
  }

  Input stored() {
    bits_ = 0;
    available_ = 0;
    const auto length = input_.little(2);
    syntax((length ^ input_.little(2)) == 65535, "DEFLATE stored block length mismatch");
    return input_.take(length);
  }

  void finish() const {
    size_check(input_.empty());
  }

private:
  Input input_;
  std::uint32_t bits_ = 0;
  unsigned available_ = 0;
};

enum class Alphabet {
  lengths,
  literal,
  distance
};

// Canonical codes form one contiguous interval per width. Offsets in the
// compact symbol array count nonzero code lengths, including any unused
// (reserved) characters needed to reconstruct the same code assignment.
class Codes final {
public:
  Codes(Alphabet alphabet, const std::uint8_t* lengths, unsigned count) {
    unsigned entries = 0;
    for (unsigned symbol = 0; symbol < count; ++symbol) {
      const unsigned width = lengths[symbol];
      if (width != 0) {
        ++counts_[width];
        max_width_ = std::max(max_width_, width);
        ++entries;
      }
    }
    unsigned end = 0;
    unsigned position = 0;
    for (unsigned width = 1; width <= max_width_; ++width) {
      first_[width] = end << 1;
      end = first_[width] + counts_[width];
      syntax(end <= (1u << width), "oversubscribed DEFLATE code");
      index_[width] = position;
      position += counts_[width];
    }
    const bool complete = end == (1u << max_width_);
    const bool singleton = alphabet != Alphabet::lengths && entries == 1 && max_width_ == 1;
    const bool unused = alphabet == Alphabet::distance && entries == 0;
    syntax(complete || singleton || unused, "incomplete DEFLATE code");

    auto cursor = index_;
    for (unsigned symbol = 0; symbol < count; ++symbol) {
      const auto width = lengths[symbol];
      if (width != 0) {
        symbols_[cursor[width]++] = symbol;
      }
    }
  }

  unsigned decode(Bits& bits) const {
    unsigned prefix = 0;
    for (unsigned width = 1; width <= max_width_; ++width) {
      // Prefix codes, unlike the extra bits, are sent most significant bit first.
      prefix = (prefix << 1) | bits.take(1);
      const unsigned offset = prefix - first_[width];
      if (offset < counts_[width]) {
        return symbols_[index_[width] + offset];
      }
    }
    throw DecodeError(Fault::syntax, "invalid DEFLATE prefix");
  }

private:
  unsigned max_width_ = 0;
  std::array<unsigned, 16> counts_{};
  std::array<unsigned, 16> first_{};
  std::array<unsigned, 16> index_{};
  std::array<std::uint16_t, 288> symbols_{};
};

struct Trees {
  Codes literals;
  Codes distances;
};

const Trees& fixed_trees() {
  static const Trees fixed = [] {
    std::array<std::uint8_t, 288> lengths{};
    std::fill_n(lengths.begin(), 144, 8);
    std::fill_n(lengths.begin() + 144, 112, 9);
    std::fill_n(lengths.begin() + 256, 24, 7);
    std::fill_n(lengths.begin() + 280, 8, 8);
    std::array<std::uint8_t, 32> distances{};
    distances.fill(5);
    return Trees{
      Codes(Alphabet::literal, lengths.data(), lengths.size()),
      Codes(Alphabet::distance, distances.data(), distances.size())
    };
  }();
  return fixed;
}

Codes meta_codes(Bits& bits) {
  static constexpr std::array<unsigned, 19> order{
    16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15
  };
  const auto count = bits.take(4) + 4;
  std::array<std::uint8_t, 19> lengths{};
  for (unsigned i = 0; i < count; ++i) {
    lengths[order[i]] = bits.take(3);
  }
  return Codes(Alphabet::lengths, lengths.data(), lengths.size());
}

Trees dynamic_trees(Bits& bits) {
  const auto literals = bits.take(5) + 257;
  const auto distances = bits.take(5) + 1;
  syntax(literals <= 286, "reserved DEFLATE HLIT");
  const auto meta = meta_codes(bits);
  std::array<std::uint8_t, 286 + 32> lengths{};
  unsigned filled = 0;
  const unsigned total = literals + distances;
  // A run can cross the literal/distance boundary.
  while (filled < total) {
    const auto code = meta.decode(bits);
    if (code < 16) {
      lengths[filled++] = code;
      continue;
    }
    std::uint8_t value = 0;
    unsigned count;
    if (code == 16) {
      syntax(filled != 0, "DEFLATE repeats a nonexistent length");
      value = lengths[filled - 1];
      count = 3 + bits.take(2);
    } else if (code == 17) {
      count = 3 + bits.take(3);
    } else {
      count = 11 + bits.take(7);
    }
    syntax(count <= total - filled, "DEFLATE code-length run overflow");
    std::fill_n(lengths.begin() + filled, count, value);
    filled += count;
  }
  syntax(lengths[256] != 0, "missing DEFLATE end-of-block code");
  return {
    Codes(Alphabet::literal, lengths.data(), literals),
    Codes(Alphabet::distance, lengths.data() + literals, distances)
  };
}

unsigned match_length(unsigned symbol, Bits& bits) {
  // RFC 1951 section 3.2.5. The final symbol is a special case with
  // no extra bits, even though the preceding range has five.
  constexpr std::array<unsigned, 29> bases{
    3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
    35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258
  };
  syntax(symbol <= 285, "reserved DEFLATE length");
  const auto index = symbol - 257;
  const auto width = index < 8 || index == 28 ? 0 : (index >> 2) - 1;
  return bases[index] + bits.take(width);
}

unsigned match_distance(unsigned symbol, Bits& bits) {
  syntax(symbol < 30, "reserved DEFLATE distance");
  if (symbol < 4) {
    return symbol + 1;
  }
  const auto width = (symbol >> 1) - 1;
  const auto base = ((2u + (symbol & 1)) << width) + 1;
  return base + bits.take(width);
}

void compressed(const Trees& trees, Bits& bits, History& history) {
  for (;;) {
    const auto symbol = trees.literals.decode(bits);
    if (symbol == 256) {
      return;
    }
    if (symbol < 256) {
      history.literal(static_cast<std::uint8_t>(symbol));
    } else {
      const auto length = match_length(symbol, bits);
      const auto distance = match_distance(trees.distances.decode(bits), bits);
      history.copy(distance, length);
    }
  }
}

} // namespace

void deflate(Input input, Output output) {
  Bits bits(input);
  History history(output);
  bool final;
  do {
    final = bits.take(1) != 0;
    switch (bits.take(2)) {
    case 0:
      history.append(bits.stored());
      break;
    case 1:
      compressed(fixed_trees(), bits, history);
      break;
    case 2:
      compressed(dynamic_trees(bits), bits, history);
      break;
    default:
      throw DecodeError(Fault::syntax, "reserved DEFLATE block type");
    }
  } while (!final);
  bits.finish();
  size_check(history.written() == output.bytes);
}

} // namespace aigpu::b2::codec::impl
