// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::codec::impl {
namespace {

void protocol(bool condition, const char* message) {
  check(condition, Fault::protocol, message);
}

void response(std::uint8_t status) {
  switch (status) {
  case 0:
    return;
  case 1:
    throw DecodeError(Fault::syntax, "port rejected compressed stream");
  case 2:
    throw DecodeError(Fault::size, "port reported length mismatch");
  case 3:
    throw DecodeError(Fault::distance, "port rejected backreference");
  case 4:
    throw DecodeError(Fault::unsupported, "port does not support this codec");
  default:
    throw DecodeError(Fault::protocol, "unknown decompression port status");
  }
}

Drive reset_drive() {
  Drive pins{};
  pins.reset = true;
  pins.output_ready = false;
  pins.response_ready = false;
  return pins;
}

void increment(std::uint64_t& count) {
  if (count < UINT64_MAX) {
    ++count;
  }
}

// One shared callback can represent a single decoder instance across many
// streams. A recursive call from the callback must leave its caller intact.
class Transaction final {
public:
  Transaction(State& state, Stats& stats)
      : state_(state)
      , lock_(state.port_mutex)
      , stats_(stats) {
    protocol(!state_.active, "decompression callback reentered its own port");
    state_.active = true;
  }

  Transaction(const Transaction&) = delete;
  Transaction& operator=(const Transaction&) = delete;

  ~Transaction() {
    if (!finished_) {
      // A truncated source or lost handshake must abort through reset.
      // Preserve the original failure if the transport itself went away.
      try {
        increment(stats_.port_cycles);
        state_.cycle(reset_drive());
      } catch (...) {
      }
    }
    state_.active = false;
  }

  void run(Format format, Input input, Output output) {
    const auto reset = reset_drive();
    step(reset);
    step(reset);
    Drive pins{};
    pins.request = true;
    pins.codec = format;
    pins.input_bytes = static_cast<std::uint32_t>(input.bytes);
    pins.output_bytes = static_cast<std::uint32_t>(output.bytes);
    for (;;) {
      pins.input_valid = !pins.request && !input.empty();
      if (pins.input_valid) {
        pins.input = *input.data;
      }
      const Sample sample = step(pins);
      const bool consumed = pins.input_valid && sample.input_ready;
      // Account at the edge, before checking protocol or the final marker.
      if (consumed) {
        increment(stats_.port_input_bytes);
      }
      if (sample.output_valid) {
        increment(stats_.port_output_bytes);
      }
      if (pins.request) {
        protocol(!sample.output_valid && !sample.response_valid,
                 "port emitted data before accepting request");
        pins.request = !sample.request_ready;
        continue;
      }
      if (sample.response_valid) {
        protocol(input.empty() && !sample.output_valid,
                 "port responded before draining input and output");
        protocol(sample.error <= 4, "unknown decompression port status");
        protocol(sample.error || output.bytes == 0, "port succeeded without exact output");
        finished_ = true;
        response(sample.error);
        return;
      }
      if (consumed) {
        input.pop();
      }
      if (sample.output_valid) {
        protocol(output.bytes != 0, "port emitted excess output");
        protocol(sample.last == (output.bytes == 1), "port last-byte marker mismatch");
        *output.take(1).data = sample.output;
      }
    }
  }

private:
  Sample step(const Drive& drive) {
    check(cycles_ < state_.options.cycle_limit, Fault::watchdog,
          "decompression port cycle budget exceeded");
    ++cycles_;
    increment(stats_.port_cycles);
    return state_.cycle(drive);
  }

  State& state_;
  std::lock_guard<std::recursive_mutex> lock_;
  Stats& stats_;
  std::uint64_t cycles_ = 0;
  bool finished_ = false;
};

} // namespace

void Record::port(Format format, Input input, Output output) {
  Transaction transaction(state_, stats_);
  transaction.run(format, input, output);
}

void Record::raw(Format format, Input input, Output output) {
  ++stats_.raw_blocks;
  if (state_.cycle) {
    port(format, input, output);
    return;
  }
  switch (format) {
  case Format::lz4:
    size_check(lz4(input, output) == output.bytes);
    return;
  case Format::snappy:
    snappy(input, output);
    return;
  case Format::deflate:
    deflate(input, output);
    return;
  default:
    throw DecodeError(Fault::unsupported, "invalid raw block codec");
  }
}

} // namespace aigpu::b2::codec::impl
