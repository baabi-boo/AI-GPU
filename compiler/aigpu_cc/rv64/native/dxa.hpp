// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_CC_RV64_DXA_HPP
#define AIGPU_CC_RV64_DXA_HPP

#include <VX_types.h>
#include <vortex2.h>

#include <array>
#include <cstdint>
#include <stdexcept>
#include <vector>

namespace aigpu {

// The launch extension contains relative DCR records. Decode only the exact
// row-major descriptor sequence used by the compiler. No arbitrary device
// configuration addresses are accepted, including unused register holes.
class DxaTable {
public:
  template <typename Reader>
  void read(Reader& input, uint32_t stages, uint32_t arena_bytes) {
    const auto count = input.read_word();
    check(count && count <= stages, "invalid DXA issue count");
    programs_.resize(stages);
    uint32_t previous = 0;
    for (uint32_t i = 0; i < count; ++i) {
      const auto ordinal = input.read_word();
      const auto slot = input.read_word();
      const auto rank = input.read_word();
      const auto size = input.read_word();
      check(ordinal > previous && ordinal <= stages, "invalid DXA stage order");
      check(slot < slots_.size() && rank && rank <= 5, "invalid DXA slot or rank");
      previous = ordinal;
      auto& record = programs_[ordinal - 1];
      if (size) {
        check(size == 3 + 3 * rank + (rank + 1) / 2, "invalid DXA write count");
        slots_[slot] = decode(input, slot, rank, arena_bytes, record.writes);
      }
      check(slots_[slot].rank == rank, "DXA slot reused before programming");
      record.local_bytes = slots_[slot].local_bytes;
    }
  }

  bool empty() const {
    return programs_.empty();
  }

  void prepare(uint32_t index, uint32_t available, uint64_t arena,
               std::vector<vx_command_t>& commands) const {
    if (empty()) {
      return;
    }
    const auto& record = programs_.at(index);
    check(available >= record.local_bytes, "DXA tile exceeds launch local memory");
    if (record.writes.empty()) {
      return;
    }

    // Only the base address words need to be relocated. The descriptor
    // storage footprint was bounded during decoding, before allocation.
    check(arena % 8 == 0 && arena < (uint64_t{1} << 48), "invalid DXA arena base");
    const uint64_t base = arena + record.writes[0].value;
    check(base < (uint64_t{1} << 48), "invalid DXA transfer base");
    for (size_t i = 0; i < record.writes.size(); ++i) {
      auto word = record.writes[i];
      if (i < 2) {
        word.value = static_cast<uint32_t>(base >> (32 * i));
      }
      vx_command_t command{};
      command.type = VX_COMMAND_DCR_WRITE;
      command.data.dcr = {word.address, word.value};
      commands.push_back(command);
    }
  }

private:
  struct Slot {
    uint32_t rank;
    uint32_t local_bytes;
  };

  struct Write {
    uint32_t address;
    uint32_t value;
  };

  struct Program {
    uint32_t local_bytes = 0;
    std::vector<Write> writes;
  };

  static void check(bool ok, const char* message) {
    if (!ok) {
      throw std::runtime_error(message);
    }
  }

  template <typename Reader>
  static Slot decode(Reader& input, uint32_t slot, uint32_t rank, uint32_t arena_bytes,
                     std::vector<Write>& writes) {
    const auto start = VX_DCR_DXA_DESC_BASE + slot * VX_DCR_DXA_DESC_STRIDE;
    auto word = [&](uint32_t offset) {
      const uint32_t expected = start + offset;
      check(input.read_word() == expected, "unexpected DXA register address");
      const uint32_t value = input.read_word();
      writes.push_back({expected, value});
      return value;
    };
    const uint32_t base = word(VX_DCR_DXA_DESC_BASE_LO_OFF);
    check(word(VX_DCR_DXA_DESC_BASE_HI_OFF) == 0, "invalid DXA displacement");
    std::array<uint32_t, 5> sizes{};
    std::array<uint32_t, 5> strides{};
    for (uint32_t i = 0; i < rank; ++i) {
      sizes[i] = word(VX_DCR_DXA_DESC_SIZE0_OFF + i);
    }
    for (uint32_t i = 1; i < rank; ++i) {
      strides[i] = word(VX_DCR_DXA_DESC_STRIDE0_OFF + i - 1);
    }
    const uint32_t meta = word(VX_DCR_DXA_DESC_META_OFF);
    check((meta & 7) == rank && meta < 32, "unsupported DXA layout");
    const uint32_t width = 1u << (meta >> 3);
    check(width <= 4 && base % width == 0 && base < arena_bytes,
          "misaligned or invalid DXA offset or element width");
    strides[0] = width;
    uint64_t end = static_cast<uint64_t>(base) + width;
    for (uint32_t i = 0; i < rank; ++i) {
      check(sizes[i] && strides[i] && strides[i] % width == 0, "invalid DXA shape or pitch");
      end += uint64_t{sizes[i] - 1} * strides[i];
      check(end <= arena_bytes, "DXA source exceeds arena");
      check(word(VX_DCR_DXA_DESC_ESTRIDE0_OFF + i) == 1, "unexpected DXA element stride");
    }
    uint32_t bytes = width;
    for (uint32_t i = 0; i < rank; i += 2) {
      uint32_t packed = word(VX_DCR_DXA_DESC_TILESIZE01_OFF + i / 2);
      for (uint32_t j = 0; j < 2 && i + j < rank; ++j) {
        const uint32_t extent = packed & 0xffff;
        check(extent && extent <= (16u << 10) / bytes, "invalid DXA tile extent");
        bytes *= extent;
        packed >>= 16;
      }
      check(!packed, "extra DXA tile dimension");
    }
    check(word(VX_DCR_DXA_DESC_CFILL_OFF) == 0, "unexpected DXA constant fill");
    return {rank, bytes};
  }

  std::array<Slot, VX_DCR_DXA_DESC_COUNT> slots_{};
  std::vector<Program> programs_;
};

} // namespace aigpu

#endif
