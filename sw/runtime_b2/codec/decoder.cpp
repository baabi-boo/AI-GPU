// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"
#include "../src/internal.hpp"

namespace aigpu::b2::codec {
namespace {

Code result(Fault reason) {
  switch (reason) {
  case Fault::syntax:
  case Fault::distance:
  case Fault::size:
  case Fault::checksum:
    return Code::malformed_data;
  case Fault::unsupported:
    return Code::not_supported;
  case Fault::protocol:
  case Fault::watchdog:
    return Code::backend_error;
  }
  return Code::internal_error;
}

void accumulate(std::uint64_t& counter, std::uint64_t delta = 1) {
  counter += std::min(UINT64_MAX - counter, delta);
}

void account(Stats& stats, const Stats& record, std::size_t input, std::size_t output,
             bool success, std::optional<Fault> fault) {
  accumulate(stats.attempts);
  accumulate(stats.input_bytes, input);
  accumulate(stats.raw_blocks, record.raw_blocks);
  accumulate(stats.stored_blocks, record.stored_blocks);
  accumulate(stats.port_cycles, record.port_cycles);
  accumulate(stats.port_input_bytes, record.port_input_bytes);
  accumulate(stats.port_output_bytes, record.port_output_bytes);
  if (success) {
    accumulate(stats.succeeded);
    accumulate(stats.output_bytes, output);
  } else {
    accumulate(stats.failed);
    if (fault == Fault::checksum) {
      accumulate(stats.checksum_errors);
    } else if (fault == Fault::protocol) {
      accumulate(stats.protocol_errors);
    } else if (fault == Fault::watchdog) {
      accumulate(stats.watchdogs);
    }
  }
}

} // namespace

const char* name(Format format) noexcept {
  switch (format) {
  case Format::lz4:
    return "lz4";
  case Format::snappy:
    return "snappy";
  case Format::deflate:
    return "deflate";
  case Format::gzip:
    return "gzip";
  case Format::zlib:
    return "zlib";
  case Format::snappy_stream:
    return "snappy_stream";
  case Format::lz4_frame:
    return "lz4_frame";
  }
  return "unknown";
}

const char* name(Fault reason) noexcept {
  switch (reason) {
  case Fault::syntax:
    return "syntax";
  case Fault::size:
    return "size";
  case Fault::distance:
    return "distance";
  case Fault::checksum:
    return "checksum";
  case Fault::unsupported:
    return "unsupported";
  case Fault::protocol:
    return "protocol";
  case Fault::watchdog:
    return "watchdog";
  }
  return "unknown";
}

DecodeError::DecodeError(Fault reason, const char* message)
    : Error(result(reason), message)
    , reason_(reason) {}

Fault DecodeError::reason() const noexcept {
  return reason_;
}

namespace impl {

State::State(Options options, Cycle cycle)
    : options(options)
    , cycle(std::move(cycle)) {
  detail::require(options.input_limit && options.output_limit && options.block_limit
                  && options.cycle_limit, Code::invalid_argument,
                  "decoder limits must be positive");
}

void State::validate(Request request, std::size_t input_bytes, std::size_t output_bytes) const {
  detail::require(request.format <= Format::lz4_frame, Code::invalid_argument,
                  "unknown decompression format");
  detail::require(input_bytes <= UINT32_MAX && output_bytes <= UINT32_MAX
                  && input_bytes <= PTRDIFF_MAX && output_bytes <= PTRDIFF_MAX,
                  Code::out_of_range, "record exceeds address or port count range");
  detail::require(input_bytes <= options.input_limit && output_bytes <= options.output_limit,
                  Code::out_of_range, "decoder byte budget exceeded");
}

void State::run(Request request, Input input, Output output) {
  Record record(*this);
  const auto update = [&](bool success, std::optional<Fault> reason) {
    const std::lock_guard<std::mutex> lock(stats_mutex);
    account(stats, record.stats(), input.bytes, output.bytes, success, reason);
  };
  try {
    record.process(request, input, output);
  } catch (const DecodeError& failure) {
    update(false, failure.reason());
    throw;
  } catch (...) {
    update(false, {});
    throw;
  }
  update(true, {});
}

} // namespace impl

Decoder::Decoder(std::shared_ptr<impl::State> state)
    : state_(std::move(state)) {}

Decoder Decoder::software(Options options) {
  return Decoder(std::make_shared<impl::State>(options, Cycle{}));
}

Decoder Decoder::port(Cycle cycle, Options options) {
  detail::require(static_cast<bool>(cycle), Code::invalid_argument, "missing decoder callback");
  return Decoder(std::make_shared<impl::State>(options, std::move(cycle)));
}

impl::State& Decoder::checked() const {
  detail::require(state_ != nullptr, Code::invalid_handle, "empty decoder");
  return *state_;
}

bool Decoder::uses_port() const {
  return static_cast<bool>(checked().cycle);
}

Options Decoder::options() const {
  return checked().options;
}

Stats Decoder::stats() const {
  auto& state = checked();
  const std::lock_guard<std::mutex> lock(state.stats_mutex);
  return state.stats;
}

std::vector<std::uint8_t> Decoder::decode(Request request, const void* input,
                                           std::size_t bytes, std::size_t output_bytes) const {
  auto& state = checked();
  state.validate(request, bytes, output_bytes);
  detail::require(!bytes || input, Code::invalid_argument, "missing compressed input");
  std::vector<std::uint8_t> output(output_bytes);
  state.run(request, {static_cast<const std::uint8_t*>(input), bytes},
            {output.data(), output.size()});
  return output;
}

Command Decoder::command(std::vector<Job> jobs) const {
  auto& state = checked();
  detail::require(!jobs.empty(), Code::invalid_argument, "empty decompression batch");
  detail::require(jobs.size() <= 512, Code::out_of_range, "too many decompression jobs");
  std::size_t input_bytes = 0;
  std::size_t output_bytes = 0;
  std::vector<Request> requests;
  std::vector<Use> uses;
  requests.reserve(jobs.size());
  uses.reserve(jobs.size() * 2);
  for (auto& job : jobs) {
    state.validate(job.request, job.source.size(), job.destination.size());
    input_bytes = detail::checked_add(input_bytes, job.source.size());
    output_bytes = detail::checked_add(output_bytes, job.destination.size());
    detail::require(input_bytes <= state.options.input_limit
                    && output_bytes <= state.options.output_limit,
                    Code::out_of_range, "decoder batch byte budget exceeded");
    requests.push_back(job.request);
    uses.push_back({std::move(job.source), Mode::read});
    uses.push_back({std::move(job.destination), Mode::write});
  }
  auto run = [decoder = state_, requests = std::move(requests)](Arguments& args) {
    for (std::size_t i = 0; i < requests.size(); ++i) {
      const auto source = i * 2;
      const auto destination = source + 1;
      decoder->run(requests[i], {args.read(source), args.size(source)},
                   {args.write(destination), args.size(destination)});
    }
  };
  return detail::Access::command(Kind::decompress, state.cycle ? "port decode" : "software decode",
                                 std::move(uses), std::move(run),
                                 detail::AliasPolicy::snapshot_inputs);
}

Command Decoder::command(Job job) const {
  std::vector<Job> batch;
  batch.push_back(std::move(job));
  return command(std::move(batch));
}

} // namespace aigpu::b2::codec
