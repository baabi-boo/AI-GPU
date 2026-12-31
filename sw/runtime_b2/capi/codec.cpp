// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"
#include <aigpu/codec.h>
#include <aigpu/codec.hpp>

namespace aigpu::b2::capi {

template <> inline constexpr auto object_type<codec::Decoder> = aigpuObjectType(AIGPU_TYPE_DECODER);

namespace {

codec::Options decode_options(const aigpuDecoderOptions* options) {
  if (!options) {
    return {};
  }
  check_options(*options);
  return {options->input_limit, options->output_limit, options->block_limit, options->cycle_limit};
}

codec::Request decode_request(const aigpuDecodeRequest& request) {
  const auto format = choice(request.format, codec::Format::lz4_frame, "invalid decompression format");
  codec::Request result{format};
  if (flag(request.verify_crc32)) {
    result.crc32 = request.crc32;
  }
  return result;
}

bool signal_bit(std::uint32_t value) {
  if (value > 1) {
    throw codec::DecodeError(codec::Fault::protocol, "invalid decompression port signal");
  }
  return value != 0;
}

struct PortState {
  PortState(aigpuDecodeCycle cycle, void* data)
      : cycle(cycle)
      , data(data) {}

  PortState(const PortState&) = delete;
  PortState& operator=(const PortState&) = delete;

  ~PortState() {
    if (destroy) {
      try {
        destroy(data);
      } catch (...) {
        // Never unwind through a final handle release.
      }
    }
  }

  codec::Sample run(const codec::Drive& pins) const {
    const aigpuDecodeDrive drive{
      pins.reset, pins.request, static_cast<aigpuDecodeFormat>(pins.codec),
      pins.input_bytes, pins.output_bytes, pins.input_valid, pins.input,
      pins.output_ready, pins.response_ready
    };
    aigpuDecodeSample sample{};
    if (cycle(data, &drive, &sample) != AIGPU_SUCCESS) {
      throw Error(Code::backend_error, "decompression port transport failed");
    }
    return {
      signal_bit(sample.request_ready),
      signal_bit(sample.input_ready),
      signal_bit(sample.output_valid),
      sample.output,
      signal_bit(sample.last),
      signal_bit(sample.response_valid),
      sample.error
    };
  }

  const aigpuDecodeCycle cycle;
  void* const data;
  aigpuDestroyFunction destroy = nullptr;
};

} // namespace
} // namespace aigpu::b2::capi

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuDecoderOptionsInit(aigpuDecoderOptions* options) {
  return invoke([&] {
    const codec::Options defaults;
    output(options) = {
      sizeof(*options), defaults.input_limit, defaults.output_limit,
      defaults.block_limit, defaults.cycle_limit
    };
  });
}

aigpuResult aigpuDecoderCreateSoftware(const aigpuDecoderOptions* options, aigpuDecoder* decoder) {
  return create<codec::Decoder>(decoder, [&] {
    return codec::Decoder::software(decode_options(options));
  });
}

aigpuResult aigpuDecoderCreatePort(const aigpuDecoderOptions* options, aigpuDecodeCycle cycle,
                                   void* data, aigpuDestroyFunction destroy, aigpuDecoder* decoder) {
  return invoke([&] {
    require(cycle != nullptr, Code::invalid_argument, "missing decompression port");
    Output<codec::Decoder> target(decoder);
    auto port = std::make_shared<PortState>(cycle, data);
    auto result = codec::Decoder::port(
        [port](const codec::Drive& drive) { return port->run(drive); },
        decode_options(options));
    port->destroy = destroy;
    target.commit(std::move(result));
  });
}

aigpuResult aigpuDecoderGetStats(aigpuDecoder decoder, aigpuDecoderStats* stats) {
  return invoke([&] {
    const auto record = get<codec::Decoder>(decoder)->stats();
    output(stats) = {
      record.attempts, record.succeeded, record.failed, record.input_bytes,
      record.output_bytes, record.raw_blocks, record.stored_blocks,
      record.port_cycles, record.port_input_bytes, record.port_output_bytes,
      record.checksum_errors, record.protocol_errors, record.watchdogs
    };
  });
}

aigpuResult aigpuDecoderDecode(aigpuDecoder decoder, const aigpuDecodeRequest* request,
                               const void* source, size_t bytes, void* destination, size_t output_bytes) {
  return invoke([&] {
    require(destination || !output_bytes, Code::invalid_argument, "missing decompression output");
    const auto decoded = get<codec::Decoder>(decoder)->decode(decode_request(input(request)),
                                                              source, bytes, output_bytes);
    if (!decoded.empty()) {
      std::memcpy(destination, decoded.data(), decoded.size());
    }
  });
}

aigpuResult aigpuDecoderCommand(aigpuDecoder decoder, size_t count,
                                const aigpuDecodeJob* jobs, aigpuCommand* destination) {
  return command(destination, [&] {
    check_array(jobs, count, 512);
    std::vector<codec::Job> batch;
    batch.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
      batch.push_back({*get<Buffer>(jobs[i].destination), *get<Buffer>(jobs[i].source),
                       decode_request(jobs[i].request)});
    }
    return get<codec::Decoder>(decoder)->command(std::move(batch));
  });
}
