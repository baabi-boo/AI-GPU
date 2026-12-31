// SPDX-License-Identifier: Apache-2.0
#include "page_move.hpp"

namespace aigpu::b2::drm {
namespace {

using impl::require;
constexpr std::size_t page = DRM_AIGPU_PAGE_BYTES;

struct Span {
  std::size_t first;
  std::size_t last;

  static Span covering(std::size_t offset, std::size_t bytes, bool managed) {
    if (!managed) {
      return {0, 0};
    }
    return {offset / page, (offset + bytes - 1) / page + 1};
  }

  std::uint32_t count() const {
    return static_cast<std::uint32_t>(last - first);
  }

  std::uint32_t overlap(Span other) const {
    auto begin = std::max(first, other.first);
    auto end = std::min(last, other.last);
    return begin < end ? static_cast<std::uint32_t>(end - begin) : 0;
  }
};

std::size_t box_span(const Box& box, std::size_t width, std::uint32_t rows, std::uint32_t planes) {
  auto span = width;
  if (rows > 1) {
    require(width <= box.row_stride, Code::invalid_argument, "paged DRM rows overlap");
    span = detail::checked_add(width, detail::checked_multiply(rows - 1, box.row_stride));
  }
  if (planes > 1) {
    require(span <= box.plane_stride, Code::invalid_argument, "paged DRM planes overlap");
    span = detail::checked_add(span, detail::checked_multiply(planes - 1, box.plane_stride));
  }
  require(span <= box.region.size(), Code::out_of_range, "paged DRM blit exceeds its region");
  return span;
}

} // namespace

std::uint32_t PagePacket::pages() const noexcept {
  return source_pages + destination_pages - shared_pages;
}

namespace impl {

PagePlan::PagePlan(Region target, Region input, PacketLimits options)
  : lease(Access::object(target)->lease)
  , destination(std::move(target))
  , source(std::move(input))
  , limits(options)
  , managed_from_(Access::object(source)->domain == Domain::managed)
  , managed_to_(Access::object(destination)->domain == Domain::managed)
  , alias_(Access::object(source) == Access::object(destination)) {
  require(Access::object(source)->lease == lease, Code::wrong_context,
          "paged DRM move crosses leases");
  require(source.mapped() && destination.mapped(), Code::invalid_argument,
          "paged DRM move requires virtual mappings");
  require(limits.pages && limits.pages <= DRM_AIGPU_SERVICE_PAGES,
          Code::invalid_argument, "invalid DRM managed pages per packet");
  require(limits.bytes && limits.bytes <= DRM_AIGPU_COPY_MAX,
          Code::invalid_argument, "invalid DRM bytes per packet");
  require(limits.commands && limits.commands <= 65536,
          Code::invalid_argument, "invalid DRM move instruction limit");
}

PagePacket PagePlan::describe(std::size_t to, std::size_t from, std::size_t bytes,
                              PacketKind kind) const {
  auto src = Span::covering(source.offset() + from, bytes, kind == PacketKind::copy && managed_from_);
  auto dst = Span::covering(destination.offset() + to, bytes, managed_to_);
  auto shared = alias_ ? src.overlap(dst) : 0;
  return {kind, to, from, bytes, src.count(), dst.count(), shared};
}

void PagePlan::add(PagePacket packet) {
  require(packets.size() < limits.commands, Code::queue_full, "DRM move instruction limit reached");
  require(packet.pages() <= limits.pages, Code::out_of_memory,
          "cannot place the smallest DRM move packet");
  cost.peak_pages = std::max(cost.peak_pages, packet.pages());
  cost.page_references += packet.pages();
  cost.payload_bytes += packet.bytes;
  ++cost.commands;
  if (packet.kind == PacketKind::copy) {
    ++cost.copies;
    cost.queue_read_bytes += packet.bytes;
  } else {
    ++cost.signals;
  }
  packets.push_back(packet);
}

void PagePlan::move(std::size_t to, std::size_t from, std::size_t bytes, bool reverse) {
  auto remaining = bytes;
  while (remaining) {
    auto at = [&](std::size_t length) {
      auto delta = reverse ? remaining - length : bytes - remaining;
      return describe(to + delta, from + delta, length, PacketKind::copy);
    };
    std::size_t size = std::min<std::size_t>(remaining, limits.bytes);
    auto packet = at(size);
    if (packet.pages() > limits.pages) {
      // Extending a prefix (or suffix) cannot remove a backing page.
      // Search the exact union size, including interleaved aliases.
      std::size_t left = 0;
      std::size_t right = size;
      while (left + 1 < right) {
        auto mid = left + (right - left) / 2;
        if (at(mid).pages() <= limits.pages) {
          left = mid;
        } else {
          right = mid;
        }
      }
      require(left != 0, Code::out_of_memory, "DRM copy needs more managed pages per packet");
      packet = at(left);
    }
    add(packet);
    remaining -= packet.bytes;
  }
}

void PagePlan::fill(std::uint64_t value) {
  require(limits.bytes >= 8, Code::invalid_argument, "DRM fill packet too small for a signal");
  require(!(destination.address() % 8) && !(destination.size() % 8), Code::invalid_argument,
          "DRM fill requires aligned words");
  word_ = value;
  std::size_t begin = 0;
  while (begin < destination.size()) {
    // Each slab gets its own signal. Within it copy only initialized
    // words. This also works when the quota permits just one page.
    auto size = destination.size() - begin;
    if (managed_to_) {
      auto alignment = (destination.offset() + begin) % page;
      size = std::min(size, limits.pages * page - alignment);
    }
    add(describe(begin, 0, 8, PacketKind::signal));
    std::size_t filled = 8;
    while (filled < size) {
      auto bytes = std::min(filled, size - filled);
      bytes = std::min<std::size_t>(bytes, limits.bytes & ~7U);
      add(describe(begin + filled, begin, bytes, PacketKind::copy));
      filled += bytes;
    }
    begin += size;
  }
}

void PagePlan::emit(Assembly& out, std::uint32_t lane, std::size_t first, std::size_t count) const {
  out.validate(source);
  out.validate(destination);
  require(count <= DRM_AIGPU_QUEUE_MAX, Code::queue_full, "DRM paged move exceeds one queue");
  Instructions stream;
  stream.reserve(count);
  for (std::size_t i = first; i < first + count; ++i) {
    const auto& packet = packets[i];
    auto to = destination.address() + packet.destination_offset;
    if (packet.kind == PacketKind::signal) {
      stream.push_back({to, word_, 0, DRM_AIGPU_CMD_SIGNAL});
    } else {
      auto from = source.address() + packet.source_offset;
      stream.push_back({to, from, packet.bytes, DRM_AIGPU_CMD_COPY});
    }
  }
  out.emit(lane, stream, {destination, source});
}

} // namespace impl

PageMove::PageMove(std::shared_ptr<const impl::PagePlan> state)
  : state_(std::move(state)) {
}

PageMove PageMove::copy(Region destination, Region source, PacketLimits limits) {
  auto plan = std::make_shared<impl::PagePlan>(destination, source, limits);
  require(source.size() == destination.size(), Code::invalid_argument, "DRM copy length mismatch");
  plan->cost.reverse = destination.overlaps(source) && destination.offset() > source.offset();
  plan->move(0, 0, source.size(), plan->cost.reverse);
  return PageMove(std::move(plan));
}

PageMove PageMove::fill64(Region destination, std::uint64_t value, PacketLimits limits) {
  auto plan = std::make_shared<impl::PagePlan>(destination, destination, limits);
  plan->fill(value);
  return PageMove(std::move(plan));
}

PageMove PageMove::blit(Box destination, Box source, std::size_t row_bytes, std::uint32_t rows,
                        std::uint32_t planes, PacketLimits limits) {
  auto plan = std::make_shared<impl::PagePlan>(destination.region, source.region, limits);
  require(row_bytes && rows && planes, Code::invalid_argument, "empty DRM paged blit");
  auto read = box_span(source, row_bytes, rows, planes);
  auto written = box_span(destination, row_bytes, rows, planes);
  require(!source.region.slice(0, read).overlaps(destination.region.slice(0, written)),
          Code::invalid_argument, "overlapping DRM paged blit operands");
  if (rows == 1 || (source.row_stride == row_bytes && destination.row_stride == row_bytes)) {
    row_bytes *= rows;
    rows = 1;
    if (source.plane_stride == row_bytes && destination.plane_stride == row_bytes) {
      row_bytes *= planes;
      planes = 1;
    }
  }
  for (std::uint32_t z = 0; z < planes; ++z) {
    for (std::uint32_t y = 0; y < rows; ++y) {
      auto from = z * source.plane_stride + y * source.row_stride;
      auto to = z * destination.plane_stride + y * destination.row_stride;
      plan->move(to, from, row_bytes, false);
    }
  }
  return PageMove(std::move(plan));
}

PageCost PageMove::cost() const {
  return impl::valid(state_, "empty DRM paged move")->cost;
}

PagePacket PageMove::packet(std::size_t index) const {
  const auto& plan = *impl::valid(state_, "empty DRM paged move");
  require(index < plan.packets.size(), Code::out_of_range, "DRM move packet out of range");
  return plan.packets[index];
}

void PageMove::encode(Encoder& encoder, std::uint32_t lane) const {
  const auto& plan = *impl::valid(state_, "empty DRM paged move");
  plan.emit(encoder.checked(), lane, 0, plan.packets.size());
}

} // namespace aigpu::b2::drm
