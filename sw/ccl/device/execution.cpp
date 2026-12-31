// SPDX-License-Identifier: Apache-2.0
#include "execution.hpp"
#include "reports.hpp"
#include "../src/common.hpp"

#include <cstring>

namespace aigpu::ccl::resident::detail {

using ccl::detail::add;
using ccl::detail::invariant;
using ccl::detail::require;
using b2::Mode;
using abi::Dispatch;
using abi::Phase;

Execution::Execution(Scratch& scratch, const RankPlan& plan, native::Queue queue,
                     const native::Kernel& kernel,
                     const native::PagePool& pool, native::Buffer input,
                     const native::WaitList& after)
    : scratch_(scratch)
    , plan_(plan.checked())
    , queue_(std::move(queue))
    , kernel_(kernel)
    , pool_(pool)
    , input_(std::move(input))
    , after_(after)
    , expected_(plan_.work) {
  if (scratch_.initialized) {
    expected_.upload_bytes -= plan_.storage.mappings;
  }
}

void Execution::check_device() {
  const auto device = queue_.device();
  require(device.handle() == pool_.device().handle(), Code::invalid_argument,
          "resident queue and allocator belong to different devices");
  threads_ = device.capabilities().threads;
  const auto options = queue_.options();
  counters_.profiled = options.profiling;
  staging_ = options.staging_bytes;
  invariant(threads_ && staging_, "invalid resident execution limits");
}

void Execution::upload(const native::Buffer& destination, const void* data) {
  const auto* source = static_cast<const std::uint8_t*>(data);
  for (std::size_t offset = 0; offset < destination.size();) {
    const auto bytes = std::min(staging_, destination.size() - offset);
    queue_.write(destination.slice(offset, bytes), source + offset, bytes).wait();
    counters_.work.upload_bytes = add(counters_.work.upload_bytes, bytes);
    offset += bytes;
  }
}

Bytes Execution::download(const native::Buffer& source) {
  auto& total = counters_.work.download_bytes;
  if (source.size() <= staging_) {
    auto data = queue_.read(source).get();
    total = add(total, data.size());
    return data;
  }
  Bytes result(source.size());
  for (std::size_t offset = 0; offset < source.size();) {
    const auto bytes = std::min(staging_, source.size() - offset);
    const auto data = queue_.read(source.slice(offset, bytes)).get();
    invariant(data.size() == bytes, "incomplete resident download");
    std::memcpy(result.data() + offset, data.data(), bytes);
    total = add(total, bytes);
    offset += bytes;
  }
  return result;
}

void Execution::allocate() {
  const auto& storage = plan_.storage;
  if (!storage.scratch) {
    return;
  }
  auto scratch = pool_.allocate(storage.scratch);
  const auto& at = plan_.placement;
  scratch_.arena = scratch.slice(0, storage.arena);
  if (storage.incoming) {
    scratch_.incoming = scratch.slice(at.incoming, storage.incoming);
  }
  if (storage.reports) {
    scratch_.reports = scratch.slice(at.reports, storage.reports);
    // Uninitialized pool pages can contain reports from an older
    // execution. Clear once, then require a fresh stamp on each launch.
    queue_.fill(scratch_.reports, 0).wait();
  }
  auto cursor = at.mappings;
  auto install = [&](const Table& table, native::Buffer& buffer) {
    if (table.empty()) {
      return;
    }
    const auto bytes = table.size() * sizeof(abi::Mapping);
    buffer = scratch.slice(cursor, bytes);
    upload(buffer, table.data());
    cursor += bytes;
  };
  install(plan_.pack, scratch_.pack);
  install(plan_.publish, scratch_.publish);
  invariant(cursor == at.mappings + storage.mappings, "resident mapping placement mismatch");
}

void Execution::dispatch(const native::Launch& launch) {
  auto event = queue_.launch(launch);
  event.wait();
  ++counters_.work.launches;
  if (counters_.profiled) {
    const auto profile = event.profile();
    counters_.launch_ns = add(counters_.launch_ns, profile.end_ns - profile.start_ns);
  }
}

std::size_t Execution::run(Phase phase, const native::Buffer& source,
                           const native::Buffer& destination, std::size_t elements) {
  invariant(elements != 0 && counters_.work.launches < UINT32_MAX,
            "invalid resident dispatch size or stamp");
  const auto& request = plan_.program.tensor().request();
  const bool mapped = phase == Phase::pack || phase == Phase::publish;
  const auto& table = phase == Phase::pack ? scratch_.pack : scratch_.publish;
  Dispatch job{};
  job.source_bytes = source.size();
  job.destination_bytes = destination.size();
  job.elements = elements;
  job.entries = mapped ? static_cast<std::uint32_t>(table.size() / sizeof(abi::Mapping)) : 0;
  job.lanes = static_cast<std::uint32_t>(std::min<std::size_t>(elements, plan_.options.lanes));
  if (scratch_.stamp == UINT32_MAX) {
    queue_.fill(scratch_.reports, 0).wait();
    scratch_.stamp = 0;
  }
  job.stamp = ++scratch_.stamp;
  job.schema = abi::version;
  job.ranks = plan_.program.tensor().layout().ranks();
  job.type = request.type;
  job.reduction = request.reduction;
  job.overflow = request.overflow;
  job.phase = phase;
  job.arithmetic = plan_.arithmetic;

  const auto reports = scratch_.reports.slice(0, job.lanes * sizeof(abi::Report));
  const auto mode = phase == Phase::combine ? Mode::read_write : Mode::write;
  auto params = native::Params::copy(job);
  params.bind(offsetof(Dispatch, source), source, Mode::read);
  params.bind(offsetof(Dispatch, destination), destination, mode);
  if (mapped) {
    params.bind(offsetof(Dispatch, mapping), table, Mode::read);
  }
  params.bind(offsetof(Dispatch, reports), reports, Mode::write);
  const auto grid = native::Geometry::cover({job.lanes}, {std::min(job.lanes, threads_)});
  dispatch(native::Launch(kernel_, grid, std::move(params)));
  return inspect(job, download(reports));
}

void Execution::provision() {
  check_device();
  invariant(!scratch_.initialized, "resident scratch already provisioned");
  allocate();
  invariant(counters_.work.upload_bytes == plan_.storage.mappings,
            "resident mapping upload accounting mismatch");
  scratch_.initialized = true;
}

void Execution::begin(const TensorPlan& tensor, Rank rank) {
  invariant(&tensor == &plan_.program.tensor(), "resident projection and transport plan differ");
  require(rank == plan_.rank, Code::invalid_rank, "resident collective bound to incorrect rank");
  require(input_.size() == plan_.storage.input, Code::invalid_shape,
          "resident collective input extent mismatch");
  if (input_.size()) {
    require(input_.device().handle() == queue_.device().handle(), Code::invalid_argument,
            "resident input belongs to a different device");
  }
  if (scratch_.initialized) {
    check_device();
  } else {
    provision();
  }
  if (!after_.empty()) {
    queue_.barrier(after_).wait();
  }
  if (plan_.storage.output) {
    output_ = pool_.allocate(plan_.storage.output);
  }
  if (input_.size()) {
    const auto elements = input_.size() / plan_.scalar_bytes;
    run(Phase::pack, input_, scratch_.arena, elements);
    counters_.work.pack_elements = elements;
  }
}

native::Buffer Execution::packet(std::size_t event) const {
  const auto& plan = plan_.program.tensor().plan();
  const auto index = plan.transfers()[event].segment;
  const auto& slot = plan.local(plan_.rank).slot(index);
  return scratch_.arena.slice(slot.offset, plan.segments()[index].wire_bytes);
}

Input Execution::send(std::size_t event) {
  outgoing_ = download(packet(event));
  ++counters_.work.send_packets;
  return {outgoing_.data(), outgoing_.size()};
}

void Execution::receive(std::size_t event, Input payload) {
  const auto target = packet(event);
  invariant(target.size() == payload.bytes, "resident packet length mismatch");
  auto& work = counters_.work;
  ++work.receive_packets;
  if (!plan_.arithmetic) {
    upload(target, payload.data);
    return;
  }
  auto source = scratch_.incoming.slice(0, payload.bytes);
  upload(source, payload.data);
  const auto& transfer = plan_.program.tensor().plan().transfers()[event];
  const bool combine = transfer.action == Action::combine;
  const auto elements = payload.bytes / plan_.wire_bytes;
  run(combine ? Phase::combine : Phase::accept, source, target, elements);
  auto& total = combine ? work.combine_elements : work.accept_elements;
  total = add(total, elements);
}

std::size_t Execution::finish() {
  std::size_t saturated = 0;
  if (output_.size()) {
    const auto elements = output_.size() / plan_.scalar_bytes;
    saturated = run(Phase::publish, scratch_.arena, output_, elements);
    counters_.work.publish_elements = elements;
  }
  verify(expected_, counters_.work);
  return saturated;
}

Result Execution::result(const transport::Receipt& receipt) {
  return {std::move(output_), receipt, counters_};
}

} // namespace aigpu::ccl::resident::detail
