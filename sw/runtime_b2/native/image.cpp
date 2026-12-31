// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

#include <cstring>
#include <fstream>
#include <set>

namespace aigpu::b2::native {
namespace {

using impl::Access;
using impl::require;

constexpr std::size_t header_size = 16;
constexpr std::size_t trailer_size = 12;
constexpr std::size_t record_size = 16;
constexpr char magic[] = "VXSYMTAB";

void malformed(bool valid, const char* message) {
  require(valid, Code::malformed_data, message);
}

template <typename T>
T little(const std::uint8_t* ptr) {
  T result = 0;
  for (std::size_t i = 0; i < sizeof(T); ++i) {
    result |= static_cast<T>(ptr[i]) << (8 * i);
  }
  return result;
}

void set_offset(std::uint8_t* ptr, std::uint32_t offset) {
  for (std::size_t i = 0; i < sizeof(offset); ++i) {
    ptr[i] = static_cast<std::uint8_t>(offset >> (8 * i));
  }
}

struct Table {
  std::size_t records;
  std::size_t first;
  std::size_t names;
};

Table locate(const std::vector<std::uint8_t>& data, std::size_t max_entries) {
  const auto end = data.size();
  if (std::memcmp(data.data() + end - 8, magic, 8) != 0) {
    return {0, end, end};
  }
  malformed(end >= header_size + trailer_size, "truncated VXSYMTAB trailer");
  const auto trailer = end - trailer_size;
  const auto records = little<std::uint32_t>(data.data() + trailer);
  malformed(records > 0 && records <= (trailer - header_size) / record_size,
            "invalid VXSYMTAB record count");
  require(records <= max_entries, Code::out_of_range, "too many kernel entries");
  const auto first = trailer - records * record_size;
  std::size_t length = 0;
  for (std::size_t i = 0; i < records; ++i) {
    const auto* record = data.data() + first + i * record_size;
    const auto offset = little<std::uint32_t>(record);
    const auto bytes = little<std::uint16_t>(record + 4);
    malformed(bytes > 0 && offset <= first - header_size && bytes <= first - header_size - offset,
              "invalid kernel name range");
    malformed(little<std::uint16_t>(record + 6) == 0, "unexpected symbol record flags");
    length = std::max(length, std::size_t(offset) + bytes);
  }
  return {records, first, first - length};
}

void parse_entries(impl::ImageData& image, const Table& table, std::size_t max_entries) {
  std::set<std::string> names;
  const auto* data = image.image.data();
  for (std::size_t i = 0; i < table.records; ++i) {
    const auto* record = data + table.first + i * record_size;
    const auto offset = little<std::uint32_t>(record);
    const auto length = little<std::uint16_t>(record + 4);
    const auto pc = little<std::uint64_t>(record + 8);
    std::string name(reinterpret_cast<const char*>(data + table.names + offset), length);
    malformed(name.find('\0') == std::string::npos, "NUL inside a kernel name");
    malformed(names.insert(name).second, "duplicate kernel entry");
    malformed(pc >= image.base && pc - image.base < image.payload && pc % 2 == 0,
              "kernel entry outside initialized instruction bytes");
    image.entries.push_back({std::move(name), pc});
  }

  // Match the loader's conventional alias for anonymous and single-entry images.
  if (table.records == 0 || (table.records == 1 && names.count("main") == 0)) {
    image.entries.push_back({"main", image.base});
  }
  require(image.entries.size() <= max_entries, Code::out_of_range, "too many kernel entries");
}

void align_records(impl::ImageData& image, const Table& table) {
  if (table.records == 0 || table.first % 8 == 0) {
    return;
  }

  // The Vortex2 loader reads record words directly. Prepend padding to its
  // string blob so every word is naturally aligned even for odd-length names.
  const auto padding = 8 - table.first % 8;
  for (std::size_t i = 0; i < table.records; ++i) {
    auto* record = image.image.data() + table.first + i * record_size;
    const auto offset = little<std::uint32_t>(record);
    malformed(offset <= UINT32_MAX - padding, "aligned kernel name offset overflows");
    set_offset(record, static_cast<std::uint32_t>(offset + padding));
  }
  image.image.insert(image.image.begin() + table.names, padding, 0);
}

Image checked(std::vector<std::uint8_t> bytes, const ImageLimits& limits);

} // namespace

Image::Image(std::shared_ptr<const impl::ImageData> data)
    : data_(std::move(data)) {}

Image Image::read(const std::string& path, const ImageLimits& limits) {
  require(!path.empty() && path.find('\0') == std::string::npos,
          Code::invalid_argument, "invalid image path");
  std::ifstream input(path, std::ios::binary | std::ios::ate);
  require(input.good(), Code::io_error, "cannot open kernel image");
  const std::streamoff length = input.tellg();
  require(length >= 0, Code::io_error, "cannot determine kernel image size");
  require(static_cast<std::uint64_t>(length) <= limits.file_bytes
          && length <= std::numeric_limits<std::streamsize>::max(),
          Code::out_of_range, "kernel image exceeds file limit");
  malformed(length > static_cast<std::streamoff>(header_size), "truncated kernel image");
  std::vector<std::uint8_t> bytes(static_cast<std::size_t>(length));
  input.seekg(0, std::ios::beg);
  input.read(reinterpret_cast<char*>(bytes.data()), length);
  require(input.good(), Code::io_error, "cannot read kernel image");
  return checked(std::move(bytes), limits);
}

Image Image::parse(const void* bytes, std::size_t size, const ImageLimits& limits) {
  require(bytes != nullptr, Code::invalid_argument, "missing kernel image");
  require(size <= limits.file_bytes, Code::out_of_range, "kernel image exceeds file limit");
  malformed(size > header_size, "truncated kernel image");
  const auto* first = static_cast<const std::uint8_t*>(bytes);
  return checked({first, first + size}, limits);
}

namespace {

Image checked(std::vector<std::uint8_t> bytes, const ImageLimits& limits) {
  auto image = std::make_shared<impl::ImageData>();
  image->image = std::move(bytes);
  image->base = little<std::uint64_t>(image->image.data());
  const auto end = little<std::uint64_t>(image->image.data() + 8);
  malformed(end > image->base && image->base % 2 == 0, "invalid kernel VMAs");
  image->size = end - image->base;
  require(image->size <= limits.memory_bytes && image->size <= SIZE_MAX,
          Code::out_of_range, "loaded kernel exceeds image memory limit");
  const auto table = locate(image->image, limits.entries);
  image->payload = table.names - header_size;
  malformed(image->payload > 0 && image->payload <= image->size, "invalid kernel payload size");
  parse_entries(*image, table, limits.entries);
  align_records(*image, table);
  return Access::image(std::move(image));
}

} // namespace

std::uint64_t Image::base() const {
  return Access::state(*this)->base;
}

std::uint64_t Image::size() const {
  return Access::state(*this)->size;
}

std::size_t Image::payload_size() const {
  return Access::state(*this)->payload;
}

const std::vector<Entry>& Image::entries() const & {
  return Access::state(*this)->entries;
}

std::vector<Entry> Image::entries() && {
  return Access::state(*this)->entries;
}

} // namespace aigpu::b2::native
