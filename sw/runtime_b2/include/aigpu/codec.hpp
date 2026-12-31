// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/runtime.hpp>

#include <optional>

namespace aigpu::b2::codec {

/// The first three values are also the raw stream request encodings.
enum class Format : std::uint8_t {
  lz4,
  snappy,
  deflate,
  gzip,
  zlib,
  snappy_stream,
  lz4_frame
};

const char* name(Format format) noexcept;

enum class Fault : std::uint8_t {
  syntax,
  size,
  distance,
  checksum,
  unsupported,
  protocol,
  watchdog
};

const char* name(Fault reason) noexcept;

class DecodeError final : public Error {
public:
  DecodeError(Fault reason, const char* message);
  Fault reason() const noexcept;

private:
  Fault reason_;
};

struct Options {
  /// Byte limits apply to the sum of jobs in a command. Block and cycle
  /// limits apply to one container and one raw block respectively.
  std::size_t input_limit = 64 * 1024 * 1024;
  std::size_t output_limit = 256 * 1024 * 1024;
  std::size_t block_limit = 65536;
  std::uint64_t cycle_limit = 1ULL << 28;
};

struct Stats {
  std::uint64_t attempts = 0;
  std::uint64_t succeeded = 0;
  std::uint64_t failed = 0;
  std::uint64_t input_bytes = 0;
  std::uint64_t output_bytes = 0;
  std::uint64_t raw_blocks = 0;
  std::uint64_t stored_blocks = 0;
  std::uint64_t port_cycles = 0;
  std::uint64_t port_input_bytes = 0;
  std::uint64_t port_output_bytes = 0;
  std::uint64_t checksum_errors = 0;
  std::uint64_t protocol_errors = 0;
  std::uint64_t watchdogs = 0;
};

struct Request {
  Format format;
  std::optional<std::uint32_t> crc32 = {};
};

struct Job {
  Buffer destination;
  Buffer source;
  Request request;
};

/// One rising edge of a byte-stream decompression port. The callback drives
/// Drive, evaluates without an edge, captures Sample, then advances one
/// cycle. Output and response ready are always asserted outside reset.
struct Drive {
  bool reset = false;
  bool request = false;
  Format codec = Format::lz4;
  std::uint32_t input_bytes = 0;
  std::uint32_t output_bytes = 0;
  bool input_valid = false;
  std::uint8_t input = 0;
  bool output_ready = true;
  bool response_ready = true;
};

struct Sample {
  bool request_ready;
  bool input_ready;
  bool output_valid;
  std::uint8_t output;
  bool last;
  bool response_valid;
  std::uint8_t error;
};

using Cycle = std::function<Sample(const Drive&)>;

namespace impl {
struct State;
}

/// A decoder selects its backend explicitly. The host handles envelopes,
/// checksums and verbatim chunks. The selected backend handles every raw
/// compressed block. Port copies share one serialized interface.
class Decoder final {
public:
  static Decoder software(Options options = {});
  static Decoder port(Cycle cycle, Options options = {});
  bool uses_port() const;
  Options options() const;
  Stats stats() const;

  /// Decode one complete record. No output escapes until all checks pass.
  /// Empty results are legal when the input format describes an empty record.
  std::vector<std::uint8_t> decode(Request request, const void* input,
                                   std::size_t bytes, std::size_t output_bytes) const;

  /// Batches replay against current input bytes and commit all destinations
  /// together. Inputs can alias destinations. Destinations must be disjoint.
  /// An error skips all subsequent jobs in this command.
  Command command(std::vector<Job> jobs) const;
  Command command(Job job) const;

private:
  explicit Decoder(std::shared_ptr<impl::State> state);
  impl::State& checked() const;
  std::shared_ptr<impl::State> state_;
};

} // namespace aigpu::b2::codec
