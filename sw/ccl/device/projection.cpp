// SPDX-License-Identifier: Apache-2.0
#include "projection.hpp"
#include "../src/common.hpp"
#include "../src/number.hpp"

namespace aigpu::ccl::resident::detail {
namespace {

using ccl::detail::add;
using ccl::detail::addressable;
using ccl::detail::multiply;
using ccl::detail::require;

std::size_t place(std::size_t& cursor, std::size_t bytes) {
  if (!bytes) {
    return 0;
  }
  constexpr std::size_t alignment = 16;
  const auto start = add(cursor, (alignment - cursor % alignment) % alignment);
  cursor = addressable(add(start, bytes));
  return start;
}

void count_launch(Projection& plan, std::size_t elements) {
  if (!elements) {
    return;
  }
  const auto lanes = std::min<std::size_t>(plan.options.lanes, elements);
  const auto bytes = multiply(lanes, sizeof(abi::Report));
  plan.storage.reports = std::max(plan.storage.reports, bytes);
  plan.work.download_bytes = add(plan.work.download_bytes, bytes);
  require(plan.work.launches < UINT32_MAX, Code::resource_limit,
          "resident launch stamp space exhausted");
  ++plan.work.launches;
}

void exchange(Projection& projection, const LocalPlan& local) {
  const auto& plan = projection.program.tensor().plan();
  auto& work = projection.work;
  for (auto event : local.events) {
    const auto& transfer = plan.transfers()[event];
    const auto& segment = plan.segments()[transfer.segment];
    const auto bytes = segment.wire_bytes;
    if (transfer.source == projection.rank) {
      ++work.send_packets;
      work.download_bytes = add(work.download_bytes, bytes);
      continue;
    }
    ++work.receive_packets;
    work.upload_bytes = add(work.upload_bytes, bytes);
    if (projection.arithmetic) {
      count_launch(projection, segment.extent.elements);
      auto& elements = transfer.action == Action::combine ? work.combine_elements : work.accept_elements;
      elements = add(elements, segment.extent.elements);
      auto& incoming = projection.storage.incoming;
      incoming = std::max(incoming, bytes);
    }
  }
}

} // namespace

Projection::Projection(transport::Program source, Rank member, Options limits)
    : program(std::move(source))
    , rank(member)
    , options(limits)
    , arithmetic(reduces(program.tensor().request().operation))
    , scalar_bytes(element_bytes(program.tensor().request().type))
    , wire_bytes(arithmetic ? ccl::detail::accumulator_bytes : scalar_bytes) {
  require(options.lanes && options.lanes <= 65536, Code::invalid_argument,
          "resident lane limit must be in [1, 65536]");
  require(options.workspace_bytes && options.workspace_bytes <= PTRDIFF_MAX, Code::invalid_argument,
          "invalid resident workspace budget");
  const auto& tensor = program.tensor();
  const auto& local = tensor.plan().local(rank);
  storage.input = tensor.input(rank).bytes();
  storage.output = tensor.output(rank).bytes();
  storage.arena = local.stats.workspace_bytes - storage.output;
  require(local.stats.workspace_bytes <= options.workspace_bytes, Code::resource_limit,
          "resident arena and output exceed device workspace budget");
  work.pack_elements = storage.input / scalar_bytes;
  work.publish_elements = storage.output / scalar_bytes;
  count_launch(*this, work.pack_elements);
  exchange(*this, local);
  count_launch(*this, work.publish_elements);
  pack = mappings(*this, Side::input);
  publish = mappings(*this, Side::output);
  const auto entries = add(pack.size(), publish.size());
  storage.mappings = multiply(entries, sizeof(abi::Mapping));
  work.upload_bytes = add(work.upload_bytes, storage.mappings);

  storage.scratch = storage.arena;
  placement.incoming = place(storage.scratch, storage.incoming);
  placement.mappings = place(storage.scratch, storage.mappings);
  placement.reports = place(storage.scratch, storage.reports);
  storage.total = addressable(add(storage.scratch, storage.output));
  require(storage.total <= options.workspace_bytes, Code::resource_limit,
          "resident projection exceeds device workspace budget");
}

} // namespace aigpu::ccl::resident::detail

namespace aigpu::ccl::resident {

RankPlan::RankPlan(std::shared_ptr<const detail::Projection> state)
    : state_(std::move(state)) {}

RankPlan RankPlan::compile(transport::Program program, Rank rank, Options options) {
  return RankPlan(std::make_shared<detail::Projection>(std::move(program), rank, options));
}

const detail::Projection& RankPlan::checked() const {
  ccl::detail::require(state_ != nullptr, Code::invalid_argument, "empty resident rank plan");
  return *state_;
}

Rank RankPlan::rank() const {
  return checked().rank;
}

Options RankPlan::options() const {
  return checked().options;
}

const transport::Program& RankPlan::program() const & {
  return checked().program;
}

transport::Program RankPlan::program() const && {
  return checked().program;
}

const Workspace& RankPlan::workspace() const & {
  return checked().storage;
}

Workspace RankPlan::workspace() const && {
  return checked().storage;
}

const Work& RankPlan::work() const & {
  return checked().work;
}

Work RankPlan::work() const && {
  return checked().work;
}

Location RankPlan::locate(Side side, std::size_t index) const {
  return detail::locate(checked(), side, index);
}

} // namespace aigpu::ccl::resident
