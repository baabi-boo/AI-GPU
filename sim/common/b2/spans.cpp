// SPDX-License-Identifier: Apache-2.0
#include "spans.h"

#include <algorithm>
#include <limits>
#include <stdexcept>

namespace vortex::b2::hbm {

namespace {
constexpr uint64_t width = Beat{}.size();
}

Span::Span(const Layout& layout, uint64_t address, uint64_t bytes)
    : address_(address)
    , bytes_(bytes) {
  if (!bytes || bytes - 1 > std::numeric_limits<uint64_t>::max() - address) {
    throw std::invalid_argument("invalid HBM byte span");
  }
  uint64_t last = (address + (bytes - 1)) / width;
  layout.channel(last);
  count_ = last - address / width + 1;
}

Fragment Span::locate(uint64_t index) const {
  if (index >= count_) {
    throw std::out_of_range("HBM fragment index outside span");
  }
  auto beat = address_ / width + index;
  auto first = index ? 0 : address_ % width;
  auto offset = index ? beat * width - address_ : 0;
  auto length = std::min(width - first, bytes_ - offset);
  return {beat, offset, static_cast<uint32_t>(first), static_cast<uint32_t>(length)};
}

Access Span::write(uint64_t index, uint32_t tag, const Bytes& data, const Bytes& enable) const {
  if (data.size() != bytes_ || (!enable.empty() && enable.size() != bytes_)) {
    throw std::invalid_argument("HBM source length differs from span");
  }
  auto part = locate(index);
  Access result{Kind::write, part.beat, tag, {}, 0};
  for (uint32_t i = 0; i < part.length; ++i) {
    auto offset = part.offset + i;
    auto byte = part.first + i;
    if (!enable.empty()) {
      if (enable[offset] > 1) {
        throw std::invalid_argument("non-binary HBM write enable");
      }
      if (!enable[offset]) {
        continue;
      }
    }
    result.data[byte] = data[offset];
    result.strobe |= uint64_t{1} << byte;
  }
  return result;
}

void Span::unpack(uint64_t index, const Beat& source, Bytes& destination) const {
  if (destination.size() != bytes_) {
    throw std::invalid_argument("HBM destination length differs from span");
  }
  auto part = locate(index);
  std::copy_n(source.data() + part.first, part.length, destination.data() + part.offset);
}

} // namespace vortex::b2::hbm
