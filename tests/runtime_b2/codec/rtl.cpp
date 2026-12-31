// SPDX-License-Identifier: Apache-2.0
#include "corpus.hpp"
#include "VVX_de_top.h"
#include <aigpu/codec.h>
#include <array>

using namespace suite;

namespace {

class Port final {
public:
  Port(int argc, char** argv) {
    context_.threads(1);
    context_.commandArgs(argc, argv);
    dut_ = std::make_unique<VVX_de_top>(&context_);
  }

  ~Port() {
    Verilated::threadContextp(&context_);
    dut_->final();
  }

  Sample step(const Drive& pins) {
    Verilated::threadContextp(&context_);
    auto& dut = *dut_;
    dut.clk = 0;
    dut.reset = pins.reset;
    dut.req_valid = pins.request;
    dut.req_codec = static_cast<unsigned>(pins.codec);
    dut.req_input_bytes = pins.input_bytes;
    dut.req_output_bytes = pins.output_bytes;
    dut.in_valid = pins.input_valid;
    dut.in_data = pins.input;
    dut.out_ready = pins.output_ready;
    dut.rsp_ready = pins.response_ready;
    dut.eval();
    const Sample sample{
      bool(dut.req_ready), bool(dut.in_ready), bool(dut.out_valid), dut.out_data,
      bool(dut.out_last), bool(dut.rsp_valid), dut.rsp_error
    };
    context_.timeInc(1);
    dut.clk = 1;
    dut.eval();
    context_.timeInc(1);
    ++cycles_;
    return sample;
  }

  std::uint64_t cycles() const {
    return cycles_;
  }

private:
  VerilatedContext context_;
  std::unique_ptr<VVX_de_top> dut_;
  std::uint64_t cycles_ = 0;
};

aigpuResult c_cycle(void* instance, const aigpuDecodeDrive* drive, aigpuDecodeSample* sample) {
  auto& port = *static_cast<Port*>(instance);
  const auto result = port.step({
    bool(drive->reset), bool(drive->request), static_cast<Format>(drive->codec),
    drive->input_bytes, drive->output_bytes, bool(drive->input_valid), drive->input,
    bool(drive->output_ready), bool(drive->response_ready)
  });
  *sample = {result.request_ready, result.input_ready, result.output_valid, result.output,
             result.last, result.response_valid, result.error};
  return AIGPU_SUCCESS;
}

void c_api(Port& port) {
  const auto start = port.cycles();
  aigpuDecoder decoder;
  expect(aigpuDecoderCreatePort(nullptr, c_cycle, &port, nullptr, &decoder) == AIGPU_SUCCESS,
         "failed to create C port");
  const Bytes lz4{0x40, 'a', 'b', 'c', 'd'};
  const Bytes snappy{4, 12, 'a', 'b', 'c', 'd'};
  const Bytes zlib{0x78, 0x9c, 0x4b, 0x4c, 0x4a, 0x4e, 0x01, 0, 3, 0xd8, 1, 0x8b};
  const Bytes expected{'a', 'b', 'c', 'd'};
  Bytes output(4);
  auto check = [&](aigpuDecodeFormat format, const Bytes& input) {
    const aigpuDecodeRequest request{format, 1, 0xed82cd11};
    std::fill(output.begin(), output.end(), 0);
    const auto result = aigpuDecoderDecode(decoder, &request, input.data(), input.size(),
                                           output.data(), output.size());
    expect(result == AIGPU_SUCCESS && output == expected, "C port produced a wrong value");
  };
  check(AIGPU_CODEC_LZ4, lz4);
  check(AIGPU_CODEC_SNAPPY, snappy);
  check(AIGPU_CODEC_ZLIB, zlib);
  aigpuDecoderStats stats;
  expect(aigpuDecoderGetStats(decoder, &stats) == AIGPU_SUCCESS, "missing C stats");
  expect(stats.port_cycles == port.cycles() - start && stats.port_output_bytes == 12
         && stats.raw_blocks == 3 && stats.succeeded == 3, "C statistics mismatch");
  expect(aigpuRelease(decoder) == AIGPU_SUCCESS, "C decoder release failed");
}

void commands(const Decoder& decoder) {
  const auto initial = decoder.stats();
  constexpr std::size_t count = 32;
  Context context;
  std::array<Buffer, count> destinations;
  std::array<Ticket, count> tickets;
  const auto input = context.allocate(6);
  const std::uint8_t data[] = {4, 12, 10, 20, 30, 40};
  context.stream().upload(input, data, sizeof(data));
  for (std::size_t i = 0; i < count; ++i) {
    destinations[i] = context.allocate(4);
    const Job job{destinations[i], input, {Format::snappy}};
    tickets[i] = context.stream().submit(decoder.command(job));
  }
  for (std::size_t i = 0; i < count; ++i) {
    expect(tickets[i].wait().ok(), tickets[i].message());
    const auto bytes = context.stream().download(destinations[i]).get();
    expect(bytes == Bytes({10, 20, 30, 40}), "command decoded wrong data");
  }
  const auto end = decoder.stats();
  expect(end.port_input_bytes - initial.port_input_bytes == count * 6, "bad concurrent input");
  expect(end.port_output_bytes - initial.port_output_bytes == count * 4, "bad concurrent output");
}

void negative_controls(Port& port) {
  const Bytes data{0x40, 'a', 'b', 'c', 'd'};
  const Request lz4{Format::lz4};
  auto run = [&](const Decoder& decoder) {
    return decoder.decode(lz4, data.data(), data.size(), 4);
  };

  codec::Options options;
  options.cycle_limit = 4;
  auto short_budget = Decoder::port([&](const Drive& pins) { return port.step(pins); }, options);
  fault(Fault::watchdog, [&] { run(short_budget); });
  expect(short_budget.stats().watchdogs == 1 && short_budget.stats().port_cycles == 5,
         "watchdog failed to abort");
  bool corrupt = true;
  auto transport = Decoder::port([&](const Drive& pins) {
    auto sample = port.step(pins);
    if (corrupt && sample.output_valid) {
      sample.last = !sample.last;
      corrupt = false;
    }
    return sample;
  });
  fault(Fault::protocol, [&] { run(transport); });
  expect(transport.stats().protocol_errors == 1, "last-byte fault missed");
  const auto accepted = transport.stats().port_output_bytes;
  expect(run(transport) == Bytes({'a', 'b', 'c', 'd'}), "recovery after abort failed");

  std::array<unsigned, 2> resets{};
  for (unsigned test = 0; test < resets.size(); ++test) {
    auto lost = Decoder::port([&](const Drive& pins) {
      auto sample = port.step(pins);
      if (pins.reset) {
        ++resets[test];
      }
      if (test == 0 && sample.output_valid && sample.last) {
        // The transport drops the final byte but delivers the success response.
        sample.output_valid = false;
      } else if (test == 1 && sample.response_valid) {
        sample.error = 7;
      }
      return sample;
    });
    fault(Fault::protocol, [&] { run(lost); });
    expect(lost.stats().protocol_errors == 1, "invalid response escaped");
  }
  expect(resets[0] == 3 && resets[1] == 3 && accepted == 1,
         "invalid response reset counts " + std::to_string(resets[0]) + ", "
         + std::to_string(resets[1]) + ", accepted bytes " + std::to_string(accepted));

  std::optional<Decoder> recursive;
  bool nested = false;
  recursive = Decoder::port([&](const Drive& pins) {
    if (!nested && pins.request) {
      nested = true;
      fault(Fault::protocol, [&] { run(*recursive); });
    }
    return port.step(pins);
  });
  expect(run(*recursive) == Bytes({'a', 'b', 'c', 'd'}), "recursive control lost outer request");
  const auto stats = recursive->stats();
  expect(nested && stats.protocol_errors == 1 && stats.succeeded == 1, "recursive call escaped");
}

} // namespace

int main(int argc, char** argv) {
  try {
    expect(argc == 3, "expected two vector files");
    Port port(argc, argv);
    const auto decoder = Decoder::port([&](const Drive& pins) { return port.step(pins); });
    expect(decoder.uses_port(), "backend not selected");
    verify(decoder, load(argv[1], true), true);
    verify(decoder, load(argv[2], false), false);
    commands(decoder);
    expect(port.cycles() == decoder.stats().port_cycles, "cycle count mismatch");
    negative_controls(port);
    c_api(port);
    std::cout << "runtime_b2 DE port, " << port.cycles() << " live cycles: PASS\n";
    return 0;
  } catch (const std::exception& error) {
    std::cerr << "FAIL " << error.what() << '\n';
    return 1;
  }
}
