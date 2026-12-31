// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"

namespace aigpu::b2::drm {
namespace impl {

void Assembly::validate(const Region& region) const {
  require(Access::object(region)->lease == lease, Code::wrong_context, "foreign DRM program operand");
  require(region.mapped(), Code::invalid_argument, "DRM program operand has no virtual address");
}

void Assembly::emit(std::uint32_t lane, const Instructions& instructions,
                    std::initializer_list<Region> pinned) {
  require(lane < lanes.size(), Code::out_of_range, "DRM lane index out of range");
  require(lease->context.reservation.queues & (1ULL << lane), Code::access_denied,
          "DRM program uses an unreserved lane");
  auto& stream = lanes[lane];
  require(instructions.size() <= DRM_AIGPU_QUEUE_MAX - stream.size(), Code::queue_full,
          "DRM program exceeds lane capacity");
  for (const auto& op : instructions) {
    int status = ag_packet_size(&op);
    if (status < 0) {
      throw DriverError(status, "encode DRM instruction");
    }
  }
  // Both insertions are nonthrowing once capacity is available.
  if (stream.capacity() - stream.size() < instructions.size()) {
    stream.reserve(std::max(stream.size() * 2, stream.size() + instructions.size()));
  }
  if (bindings.capacity() - bindings.size() < pinned.size()) {
    bindings.reserve(std::max(bindings.size() * 2, bindings.size() + pinned.size()));
  }
  bindings.insert(bindings.end(), pinned.begin(), pinned.end());
  stream.insert(stream.end(), instructions.begin(), instructions.end());
}

} // namespace impl

using impl::Access;
using impl::Instructions;
using impl::require;

namespace {

std::uint32_t comparison(Compare operation) {
  switch (operation) {
  case Compare::equal:
    return DRM_AIGPU_COMPARE_EQ;
  case Compare::at_least:
    return DRM_AIGPU_COMPARE_GE;
  case Compare::greater:
    return DRM_AIGPU_COMPARE_GT;
  case Compare::different:
    return DRM_AIGPU_COMPARE_NE;
  default:
    throw Error(Code::invalid_argument, "unknown DRM comparison");
  }
}

void move(Instructions& result, std::uint64_t destination, std::uint64_t source,
          std::size_t bytes, bool reverse) {
  auto remaining = bytes;
  while (remaining) {
    require(result.size() < DRM_AIGPU_QUEUE_MAX, Code::queue_full, "DRM copy exceeds lane capacity");
    auto size = std::min<std::size_t>(remaining, DRM_AIGPU_COPY_MAX);
    auto offset = reverse ? remaining - size : bytes - remaining;
    result.push_back({destination + offset, source + offset, size, DRM_AIGPU_CMD_COPY});
    remaining -= size;
  }
}

std::size_t extent(const Box& box, std::size_t width, std::size_t rows, std::size_t planes) {
  auto span = width;
  if (rows > 1) {
    require(box.row_stride >= width, Code::invalid_argument, "overlapping DRM blit rows");
    span = detail::checked_add(span, detail::checked_multiply(rows - 1, box.row_stride));
  }
  if (planes > 1) {
    require(box.plane_stride >= span, Code::invalid_argument, "overlapping DRM blit planes");
    span = detail::checked_add(span, detail::checked_multiply(planes - 1, box.plane_stride));
  }
  require(span <= box.region.size(), Code::out_of_range, "DRM blit exceeds operand");
  return span;
}

} // namespace

Encoder::Encoder(Lease lease)
  : assembly_(std::make_unique<impl::Assembly>()) {
  assembly_->lease = Access::state(lease);
}

Encoder::~Encoder() = default;
Encoder::Encoder(Encoder&&) noexcept = default;
Encoder& Encoder::operator=(Encoder&&) noexcept = default;

impl::Assembly& Encoder::checked() const {
  require(assembly_ != nullptr, Code::invalid_handle, "empty DRM encoder");
  return *assembly_;
}

void Encoder::expect(const Region& region, std::uint64_t version) {
  auto& assembly = checked();
  const auto& object = Access::object(region);
  require(object->lease == assembly.lease, Code::wrong_context, "foreign DRM data guard");
  require(version != 0, Code::invalid_argument, "DRM data guard requires a nonzero version");
  for (const auto& guard : assembly.guards) {
    if (guard.object == object) {
      require(guard.version == version, Code::invalid_argument, "conflicting DRM version guards");
      return;
    }
  }
  assembly.guards.push_back({object, version});
}

void Encoder::copy(std::uint32_t lane, Region destination, Region source) {
  auto& assembly = checked();
  assembly.validate(destination);
  assembly.validate(source);
  require(destination.size() == source.size(), Code::invalid_argument, "DRM copy lengths differ");
  // Two different mappings can still cover the same physical bytes.
  // Select the direction by object offset, independently of VA placement.
  bool reverse = destination.overlaps(source) && destination.offset() > source.offset();
  Instructions stream;
  move(stream, destination.address(), source.address(), source.size(), reverse);
  assembly.emit(lane, stream, {destination, source});
}

void Encoder::blit(std::uint32_t lane, Box destination, Box source, std::size_t row_bytes,
                   std::uint32_t rows, std::uint32_t planes) {
  auto& assembly = checked();
  assembly.validate(destination.region);
  assembly.validate(source.region);
  require(row_bytes && rows && planes, Code::invalid_argument, "empty DRM blit");
  auto destination_bytes = extent(destination, row_bytes, rows, planes);
  auto source_bytes = extent(source, row_bytes, rows, planes);
  require(!destination.region.slice(0, destination_bytes).overlaps(source.region.slice(0, source_bytes)),
          Code::invalid_argument, "DRM blit has intersecting operands");
  if (rows == 1 || (source.row_stride == row_bytes && destination.row_stride == row_bytes)) {
    row_bytes = detail::checked_multiply(row_bytes, rows);
    rows = 1;
    if (source.plane_stride == row_bytes && destination.plane_stride == row_bytes) {
      row_bytes = detail::checked_multiply(row_bytes, planes);
      planes = 1;
    }
  }
  Instructions stream;
  for (std::uint32_t plane = 0; plane < planes; ++plane) {
    auto to = destination.region.address() + plane * destination.plane_stride;
    auto from = source.region.address() + plane * source.plane_stride;
    for (std::uint32_t row = 0; row < rows; ++row) {
      move(stream, to + row * destination.row_stride, from + row * source.row_stride, row_bytes, false);
    }
  }
  assembly.emit(lane, stream, {destination.region, source.region});
}

void Encoder::fill64(std::uint32_t lane, Region destination, std::uint64_t word) {
  auto& assembly = checked();
  assembly.validate(destination);
  require(destination.size() % 8 == 0, Code::invalid_argument, "DRM fill requires complete words");
  const auto base = destination.address();
  Instructions stream{{base, word, 0, DRM_AIGPU_CMD_SIGNAL}};
  std::size_t initialized = 8;
  while (initialized < destination.size()) {
    auto bytes = std::min(initialized, destination.size() - initialized);
    move(stream, base + initialized, base, bytes, false);
    initialized += bytes;
  }
  assembly.emit(lane, stream, {destination});
}

void Encoder::signal(std::uint32_t lane, Region destination, std::uint64_t value) {
  auto& assembly = checked();
  assembly.validate(destination);
  require(destination.size() == 8, Code::invalid_argument, "DRM signal requires one word");
  assembly.emit(lane, {{destination.address(), value, 0, DRM_AIGPU_CMD_SIGNAL}}, {destination});
}

void Encoder::wait(std::uint32_t lane, Region source, std::uint64_t target, Compare compare) {
  auto& assembly = checked();
  assembly.validate(source);
  require(source.size() == 8, Code::invalid_argument, "DRM wait requires one word");
  assembly.emit(lane, {{source.address(), target, comparison(compare), DRM_AIGPU_CMD_WAIT}}, {source});
}

void Encoder::fence(std::uint32_t lane, Scope scope) {
  require(scope == Scope::dma || scope == Scope::gpu, Code::invalid_argument, "unknown DRM fence");
  auto encoded = scope == Scope::gpu ? DRM_AIGPU_FENCE_GPU : DRM_AIGPU_FENCE_DMA;
  checked().emit(lane, {{encoded, 0, 0, DRM_AIGPU_CMD_FENCE}}, {});
}

Program Encoder::finish() const {
  return Program(std::make_shared<impl::ProgramState>(checked()));
}

} // namespace aigpu::b2::drm
