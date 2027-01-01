// SPDX-License-Identifier: Apache-2.0
#include "hbm.h"

#include <algorithm>
#include <initializer_list>
#include <stdexcept>

namespace vortex::b2::hbm {

namespace {

uint32_t bits(uint32_t maximum) {
  uint32_t width = 0;
  while (maximum != 0) {
    maximum >>= 1;
    ++width;
  }
  return width;
}

bool power_of_two(uint32_t value) {
  return value && !(value & (value - 1));
}

uint32_t mask(uint32_t width) {
  return static_cast<uint32_t>((uint64_t{1} << width) - 1);
}

} // namespace

void Timing::validate(uint32_t banks) const {
  if (!banks || !activate_to_column || !precharge || row_active < activate_to_column
      || !four_activates || refresh_period < banks || !refresh_recovery
      || activate_long < activate_short || column_long < column_short || !age_limit) {
    throw std::invalid_argument("inconsistent HBM timing constraints");
  }
  if (std::max({row_active, precharge, four_activates, refresh_recovery, activate_long,
                column_long, read_precharge, write_recovery, write_to_read, read_to_write}) > 65536
      || refresh_period > 0x7fffffff || age_limit > 0x7fffffff) {
    throw std::invalid_argument("HBM timing interval is not representable");
  }
}

Layout::Layout(const Geometry& geometry)
    : geometry_(geometry) {
  if (!power_of_two(geometry.channels) || geometry.channels > 128
      || !power_of_two(geometry.banks) || geometry.banks > 256
      || !geometry.groups || geometry.banks % geometry.groups) {
    throw std::invalid_argument("invalid HBM bank or channel organization");
  }
  if (!geometry.slots || geometry.slots > 256 || !geometry.generation_bits
      || !geometry.tag_bits || geometry.tag_bits > 32) {
    throw std::invalid_argument("invalid HBM reservation widths");
  }
  channel_bits_ = bits(geometry.channels - 1);
  bank_bits_ = bits(geometry.banks - 1);
  slot_bits_ = std::max(1u, bits(geometry.slots - 1));
  if (!geometry.row_bits || geometry.row_bits > 32 || !geometry.column_bits
      || geometry.column_bits > 32 || geometry.generation_bits > 32 - slot_bits_) {
    throw std::invalid_argument("HBM address or token field too wide");
  }
  address_bits_ = channel_bits_ + bank_bits_ + geometry.column_bits + geometry.row_bits;
  if (address_bits_ > 58) {
    throw std::invalid_argument("HBM byte address exceeds 64 bits");
  }
  slot_mask_ = mask(slot_bits_);
  tag_mask_ = mask(geometry.tag_bits);
  generation_mask_ = mask(geometry.generation_bits);
}

uint32_t Layout::channel(uint64_t address) const {
  if (address >= beats()) {
    throw std::out_of_range("HBM address exceeds capacity");
  }
  return static_cast<uint32_t>(address) & (geometry_.channels - 1);
}

Location Layout::locate(uint64_t address) const {
  channel(address);
  address >>= channel_bits_;
  uint32_t column = static_cast<uint32_t>(address) & mask(geometry_.column_bits);
  address >>= geometry_.column_bits;
  uint32_t bank = static_cast<uint32_t>(address) & (geometry_.banks - 1);
  return {bank, static_cast<uint32_t>(address >> bank_bits_), column};
}

uint64_t Layout::address(uint32_t channel, Location location) const {
  if (channel >= geometry_.channels || location.bank >= geometry_.banks
      || location.column > mask(geometry_.column_bits)
      || location.row > mask(geometry_.row_bits)) {
    throw std::out_of_range("invalid HBM physical location");
  }
  uint64_t result = location.row;
  result = (result << bank_bits_) | location.bank;
  result = (result << geometry_.column_bits) | location.column;
  return (result << channel_bits_) | channel;
}

uint64_t Layout::from_bytes(uint64_t address) const {
  if (address % Beat{}.size()) {
    throw std::invalid_argument("unaligned HBM byte address");
  }
  uint64_t beat = address / Beat{}.size();
  channel(beat);
  return beat;
}

void Layout::check(const Request& request) const {
  channel(request.address);
  if (request.tag > tag_mask_) {
    throw std::invalid_argument("HBM request tag does not fit");
  }
}

void Layout::check(const Completion& completion) const {
  // Nonexistent slots inside the wire width are protocol faults,
  // distinct from host inputs that cannot appear on the wire.
  if (generation(completion.token) > generation_mask_) {
    throw std::invalid_argument("HBM completion token does not fit");
  }
}

uint32_t Layout::token(uint32_t generation, uint32_t slot) const {
  if (slot >= geometry_.slots || generation > generation_mask_) {
    throw std::out_of_range("invalid HBM reservation identity");
  }
  return (generation << slot_bits_) | slot;
}

} // namespace vortex::b2::hbm
