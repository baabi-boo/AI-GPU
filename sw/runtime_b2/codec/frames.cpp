// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::codec::impl {
namespace {

void checksum(std::uint32_t expected, std::uint32_t actual) {
  check(expected == actual, Fault::checksum, "compressed stream checksum mismatch");
}

void supported(bool condition, const char* message) {
  check(condition, Fault::unsupported, message);
}

void terminated_field(Input& input) {
  while (input.pop() != 0) {
    // FNAME and FCOMMENT include a terminating NUL.
  }
}

void snappy_identifier(Input identifier) {
  constexpr std::array<std::uint8_t, 6> marker{'s', 'N', 'a', 'P', 'p', 'Y'};
  syntax(identifier.bytes == marker.size()
         && std::equal(marker.begin(), marker.end(), identifier.data),
         "invalid Snappy stream identifier");
}

struct Lz4Descriptor {
  std::size_t maximum;
  bool block_checksum;
  bool content_checksum;
};

Lz4Descriptor lz4_descriptor(Input& input, std::size_t output_bytes) {
  syntax(input.little(4) == 0x184d2204, "invalid LZ4 frame magic");
  const auto descriptor = input;
  const auto flags = input.pop();
  const auto sizes = input.pop();
  syntax((flags & 0xc2) == 0x40 && (sizes & 0x8f) == 0, "invalid LZ4 frame descriptor");
  supported(flags & 0x20, "dependent LZ4 frame blocks require a shared dictionary");
  supported(!(flags & 1), "LZ4 external dictionaries are not supported");
  const auto size_code = sizes >> 4;
  syntax(size_code >= 4, "reserved LZ4 block size");
  const std::size_t maximum = std::size_t(65536) << ((size_code - 4) * 2);
  if (flags & 8) {
    const auto low = input.little(4);
    const auto high = input.little(4);
    size_check(high == 0 && low == output_bytes);
  }
  const Input header{descriptor.data, descriptor.bytes - input.bytes};
  checksum(input.pop(), (xxh32(header) >> 8) & 255);
  return {maximum, (flags & 16) != 0, (flags & 4) != 0};
}

} // namespace

void Record::count_block() {
  check(blocks_ < state_.options.block_limit, Fault::size, "too many container blocks");
  ++blocks_;
}

void Record::stored(Input input, Output output) {
  size_check(input.bytes == output.bytes);
  if (input.bytes) {
    std::memcpy(output.data, input.data, input.bytes);
  }
  ++stats_.stored_blocks;
}

void Record::gzip(Input input, Output output) {
  const auto start = input;
  input.expect(0x1f);
  input.expect(0x8b);
  supported(input.pop() == 8, "gzip requires DEFLATE");
  const auto flags = input.pop();
  syntax((flags & 0xe0) == 0, "reserved gzip flags");
  input.take(6); // modification time, extra flags, OS
  if (flags & 4) {
    input.take(input.little(2));
  }
  if (flags & 8) {
    terminated_field(input);
  }
  if (flags & 16) {
    terminated_field(input);
  }
  if (flags & 2) {
    const Input header{start.data, start.bytes - input.bytes};
    checksum(input.little(2), crc32(header) & 65535);
  }
  syntax(input.bytes > 8, "missing gzip member payload or trailer");
  const auto payload = input.take(input.bytes - 8);
  const auto expected = input.little(4);
  size_check(input.little(4) == output.bytes);
  count_block();
  raw(Format::deflate, payload, output);
  checksum(expected, crc32(output.view()));
}

void Record::zlib(Input input, Output output) {
  const unsigned method = input.pop();
  const unsigned flags = input.pop();
  syntax(((method << 8) | flags) % 31 == 0, "invalid zlib FCHECK");
  syntax((method >> 4) <= 7, "invalid zlib window size");
  supported(method == 0x78, "zlib requires DEFLATE with a 32 KiB window");
  supported(!(flags & 32), "zlib preset dictionaries are not supported");
  syntax(input.bytes > 4, "missing zlib payload or trailer");
  const auto payload = input.take(input.bytes - 4);
  count_block();
  raw(Format::deflate, payload, output);
  checksum(input.big(4), adler32(output.view()));
}

void Record::snappy_stream(Input input, Output output) {
  bool started = false;
  while (!input.empty()) {
    count_block();
    const auto tag = input.pop();
    auto chunk = input.take(input.little(3));
    if (tag == 255) {
      snappy_identifier(chunk);
      started = true;
      continue;
    }
    syntax(started, "missing initial Snappy stream identifier");
    if (tag >= 128) {
      continue; // skippable extension or padding
    }
    supported(tag < 2, "unrecognized mandatory Snappy chunk");
    const auto expected = chunk.little(4);
    auto header = chunk;
    const auto bytes = tag == 0 ? snappy_length(header) : chunk.bytes;
    size_check(bytes <= 65536);
    const auto part = output.take(bytes);
    if (tag == 0) {
      raw(Format::snappy, chunk, part);
    } else {
      stored(chunk, part);
    }
    checksum(expected, masked_crc32c(part.view()));
  }
  syntax(started, "empty Snappy stream");
  size_check(output.bytes == 0);
}

void Record::lz4_frame(Input input, Output output) {
  const auto frame = lz4_descriptor(input, output.bytes);
  const auto complete = output;
  for (;;) {
    const auto descriptor = input.little(4);
    if (descriptor == 0) {
      break;
    }
    count_block();
    const auto length = descriptor & 0x7fffffffu;
    size_check(length <= frame.maximum);
    const auto block = input.take(length);
    if (frame.block_checksum) {
      checksum(input.little(4), xxh32(block));
    }
    if (descriptor & 0x80000000u) {
      stored(block, output.take(length));
    } else {
      // A frame gives the compressed size only. Scan token lengths without
      // materializing any bytes to obtain the exact port output budget.
      const auto bytes = lz4(block, {nullptr, std::min(frame.maximum, output.bytes)});
      raw(Format::lz4, block, output.take(bytes));
    }
  }
  size_check(output.bytes == 0);
  if (frame.content_checksum) {
    checksum(input.little(4), xxh32(complete.view()));
  }
  size_check(input.empty());
}

void Record::process(Request request, Input input, Output output) {
  switch (request.format) {
  case Format::lz4:
  case Format::snappy:
  case Format::deflate:
    count_block();
    raw(request.format, input, output);
    break;
  case Format::gzip:
    gzip(input, output);
    break;
  case Format::zlib:
    zlib(input, output);
    break;
  case Format::snappy_stream:
    snappy_stream(input, output);
    break;
  case Format::lz4_frame:
    lz4_frame(input, output);
    break;
  }
  if (request.crc32) {
    checksum(*request.crc32, crc32(output.view()));
  }
}

} // namespace aigpu::b2::codec::impl
