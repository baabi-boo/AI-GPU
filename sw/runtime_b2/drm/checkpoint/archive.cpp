// SPDX-License-Identifier: Apache-2.0
#include "archive.hpp"
#include "../../codec/internal.hpp"

#include <istream>
#include <ostream>

namespace aigpu::b2::drm::impl {
namespace {

constexpr std::size_t prefix = 16;
constexpr std::uint8_t version = 1;
static_assert(image_tag.size() == 8 && delta_tag.size() == 8);

std::uint32_t number(const std::uint8_t* data, std::size_t count) {
  std::uint32_t result = 0;
  for (std::size_t i = 0; i < count; ++i) {
    result |= std::uint32_t(data[i]) << (i * 8);
  }
  return result;
}

std::size_t length(const std::uint8_t* data, std::string_view tag, ImageLimits limits) {
  syntax(!std::memcmp(data, tag.data(), 8), "incorrect DRM archive type");
  syntax(number(data + 8, 2) == version && number(data + 10, 2) == header_size,
         "unsupported DRM archive header");
  auto extent = number(data + 12, 4);
  syntax(extent >= header_size + checksum_size, "invalid DRM archive length");
  check_counts(0, 0, extent, limits);
  return extent;
}

} // namespace

std::uint32_t checksum(const Bytes& archive) {
  return number(archive.data() + archive.size() - checksum_size, checksum_size);
}

Writer::Writer(std::string_view tag, std::size_t extent)
  : extent_(extent) {
  check_counts(0, 0, extent, {});
  output_.reserve(extent);
  text(tag);
  put(version, 2);
  put(header_size, 2);
  put(extent, 4);
}

void Writer::put(std::uint64_t value, std::size_t bytes) {
  for (std::size_t i = 0; i < bytes; ++i) {
    output_.push_back(static_cast<std::uint8_t>(value));
    value >>= 8;
  }
  require(!value, Code::out_of_range, "DRM archive field too wide");
}

void Writer::text(std::string_view value) {
  output_.insert(output_.end(), value.begin(), value.end());
}

void Writer::payload(const Packed& block) {
  put(block.literal, 8);
  put(block.repeated, 8);
  put(block.data.size(), 4);
  output_.insert(output_.end(), block.data.begin(), block.data.end());
}

Bytes Writer::finish() {
  put(codec::impl::crc32({output_.data(), output_.size()}), checksum_size);
  syntax(output_.size() == extent_, "inconsistent DRM archive encoding size");
  return std::move(output_);
}

Reader::Reader(const void* data, std::size_t bytes, std::string_view tag, ImageLimits limits)
  : cursor_(static_cast<const std::uint8_t*>(data)), remaining_(bytes) {
  require(data, Code::invalid_argument, "missing DRM archive");
  syntax(bytes >= prefix, "truncated DRM archive header");
  syntax(length(cursor_, tag, limits) == bytes, "unexpected DRM archive extent");
  remaining_ -= checksum_size;
  syntax(number(cursor_ + remaining_, checksum_size) == codec::impl::crc32({cursor_, remaining_}),
         "incorrect DRM archive checksum");
  take(prefix);
}

const std::uint8_t* Reader::take(std::size_t count) {
  syntax(count <= remaining_, "truncated DRM archive");
  auto result = cursor_;
  cursor_ += count;
  remaining_ -= count;
  return result;
}

std::uint32_t Reader::get(std::size_t bytes) {
  return number(take(bytes), bytes);
}

std::uint64_t Reader::address() {
  std::uint64_t low = get(4);
  return low | (std::uint64_t(get(4)) << 32);
}

bool Reader::flag() {
  auto value = get(1);
  syntax(value <= 1, "invalid DRM archive flag");
  return value != 0;
}

void Reader::zeros(std::size_t bytes) {
  syntax(!get(bytes), "nonzero DRM archive reserved field");
}

std::string Reader::name(std::size_t bytes) {
  syntax(bytes <= max_name, "oversized DRM archive name");
  return {reinterpret_cast<const char*>(take(bytes)), bytes};
}

Content Reader::payload() {
  drm_aigpu_block block{};
  block.literal = address();
  block.repeated = address();
  block.bytes = get(4);
  syntax(block.bytes <= block_size, "oversized DRM archive block");
  std::memcpy(block.data, take(block.bytes), block.bytes);
  syntax(!ag_check_block(&block), "invalid DRM archive line encoding");
  return pack(block);
}

Location Reader::location() {
  auto code = get(1);
  syntax(code <= static_cast<unsigned>(Location::local), "unknown DRM page location");
  return static_cast<Location>(code);
}

Advice Reader::advice() {
  drm_aigpu_advice value{};
  value.priority = get(1);
  value.preferred = get(1);
  value.flags = get(1);
  syntax(value.priority <= DRM_AIGPU_PRIORITY_MAX && value.preferred <= DRM_AIGPU_DOMAIN_LOCAL
             && !(value.flags & ~DRM_AIGPU_RETAIN),
         "invalid DRM archive advice");
  return decode(value);
}

void Reader::finish() {
  syntax(!remaining_, "unexpected trailing data in DRM archive");
}

Bytes load(std::istream& input, std::string_view tag, ImageLimits limits) {
  try {
    Bytes data(prefix);
    input.read(reinterpret_cast<char*>(data.data()), prefix);
    require(bool(input), Code::io_error, "cannot read DRM archive header");
    data.resize(length(data.data(), tag, limits));
    input.read(reinterpret_cast<char*>(data.data() + prefix), data.size() - prefix);
    require(bool(input), Code::io_error, "cannot read complete DRM archive");
    return data;
  } catch (const std::ios_base::failure&) {
    throw Error(Code::io_error, "failed DRM archive read");
  }
}

void save(std::ostream& output, const Bytes& archive) {
  try {
    output.write(reinterpret_cast<const char*>(archive.data()), archive.size());
    require(bool(output), Code::io_error, "cannot write complete DRM archive");
  } catch (const std::ios_base::failure&) {
    throw Error(Code::io_error, "failed DRM archive write");
  }
}

} // namespace aigpu::b2::drm::impl
