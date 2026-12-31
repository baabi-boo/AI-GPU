// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"

namespace aigpu::b2::drm::impl {

constexpr std::string_view image_tag = "AIGPUMEM";
constexpr std::string_view delta_tag = "AIGPUDLT";

class Writer {
public:
  Writer(std::string_view tag, std::size_t extent);
  void put(std::uint64_t value, std::size_t bytes);
  void text(std::string_view value);
  void payload(const Packed& block);
  Bytes finish();

private:
  std::size_t extent_;
  Bytes output_;
};

class Reader {
public:
  Reader(const void* data, std::size_t bytes, std::string_view tag, ImageLimits limits);

  std::uint32_t get(std::size_t bytes);
  std::uint64_t address();
  bool flag();
  void zeros(std::size_t bytes);
  std::string name(std::size_t bytes);
  Content payload();
  Location location();
  Advice advice();
  void finish();

private:
  const std::uint8_t* take(std::size_t count);
  const std::uint8_t* cursor_;
  std::size_t remaining_;
};

std::uint32_t checksum(const Bytes& archive);
Bytes load(std::istream& input, std::string_view tag, ImageLimits limits);
void save(std::ostream& output, const Bytes& archive);

} // namespace aigpu::b2::drm::impl
