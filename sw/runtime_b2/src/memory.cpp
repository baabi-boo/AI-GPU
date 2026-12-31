// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cstring>
#include <iterator>
#include <new>

namespace aigpu::b2::detail {

Slab::Slab(std::size_t bytes)
    : size(bytes)
    , spans{{0, bytes, true}}
    , bytes(static_cast<std::uint8_t*>(::operator new(bytes, std::align_val_t(alignment)))) {}

Slab::~Slab() {
  ::operator delete(bytes, std::align_val_t(alignment));
}

Slab::Iterator Slab::reserve(Iterator position, std::size_t bytes) {
  if (position->extent > bytes) {
    spans.insert(std::next(position), {position->offset + bytes, position->extent - bytes, true});
    position->extent = bytes;
  }
  position->free = false;
  return position;
}

void Slab::release(Iterator position) noexcept {
  position->free = true;
  auto right = std::next(position);
  if (right != spans.end() && right->free) {
    position->extent += right->extent;
    spans.erase(right);
  }
  if (position != spans.begin()) {
    auto left = std::prev(position);
    if (left->free) {
      left->extent += position->extent;
      spans.erase(position);
    }
  }
}

bool Slab::idle() const noexcept {
  return spans.size() == 1 && spans.front().free;
}

Allocation::Allocation(std::shared_ptr<Pool> pool, std::size_t bytes)
    : pool(std::move(pool))
    , size(bytes) {}

Allocation::~Allocation() {
  release();
}

std::uint8_t* Allocation::data() const noexcept {
  return slab_->bytes + position_->offset;
}

bool Allocation::active() const noexcept {
  return !retiring_.load(std::memory_order_acquire);
}

void Allocation::mark_retiring() noexcept {
  retiring_.store(true, std::memory_order_release);
}

void Allocation::release() noexcept {
  if (slab_ != nullptr) {
    pool->release(*this);
  }
}

Pool::Pool(const Options& options)
    : limit_(options.memory_limit)
    , normal_slab_(options.slab_size)
    , cache_limit_(options.cache_limit) {}

void Pool::grow(Allocation& allocation, std::size_t extent) {
  const std::size_t available = limit_ - stats_.reserved_bytes;
  const std::size_t total = available + stats_.idle_bytes;
  require(extent <= total, Code::out_of_memory, "pool capacity exhausted");
  const auto bytes = total >= normal_slab_ ? std::max(extent, normal_slab_) : extent;
  if (bytes > available) {
    trim_locked(total - bytes);
  }
  slabs_.emplace_back(bytes);
  Slab& slab = slabs_.back();
  try {
    allocation.position_ = slab.reserve(slab.spans.begin(), extent);
  } catch (...) {
    slabs_.pop_back();
    throw;
  }
  allocation.slab_ = &slab;
  ++stats_.slab_allocations;
  stats_.reserved_bytes += bytes;
  stats_.peak_reserved_bytes = std::max(stats_.peak_reserved_bytes, stats_.reserved_bytes);
}

std::shared_ptr<Allocation> Pool::allocate(std::size_t bytes) {
  require(bytes > 0, Code::invalid_argument, "empty allocation");
  constexpr std::size_t align = Slab::alignment;
  const auto extent = checked_add(bytes, align - 1) & ~(align - 1);
  require(extent <= limit_, Code::out_of_memory, "allocation exceeds pool capacity");
  auto allocation = std::make_shared<Allocation>(shared_from_this(), bytes);
  {
    std::lock_guard<std::mutex> lock(mutex_);
    require(!sealed_, Code::closed, "partition pool sealed");
    require(last_id_ != std::numeric_limits<std::uint64_t>::max(),
            Code::out_of_range, "allocation identity space exhausted");
    std::size_t best_extent = 0;
    Slab* best = nullptr;
    Slab::Iterator position;
    for (auto& slab : slabs_) {
      for (auto it = slab.spans.begin(); it != slab.spans.end(); ++it) {
        if (it->free && it->extent >= extent && (!best || it->extent < best_extent)) {
          best_extent = it->extent;
          best = &slab;
          position = it;
        }
      }
      if (best_extent == extent) {
        break;
      }
    }

    if (best) {
      const bool idle = best->idle();
      allocation->position_ = best->reserve(position, extent);
      allocation->slab_ = best;
      if (idle) {
        stats_.idle_bytes -= best->size;
      }
      ++stats_.reused_buffers;
    } else {
      grow(*allocation, extent);
    }
    allocation->id = ++last_id_;
    ++stats_.live_buffers;
    stats_.live_bytes += bytes;
    stats_.peak_live_bytes = std::max(stats_.peak_live_bytes, stats_.live_bytes);
  }
  std::memset(allocation->data(), 0, bytes);
  return allocation;
}

void Pool::release(Allocation& allocation) noexcept {
  std::lock_guard<std::mutex> lock(mutex_);
  auto& slab = *allocation.slab_;
  slab.release(allocation.position_);
  allocation.slab_ = nullptr;
  --stats_.live_buffers;
  stats_.live_bytes -= allocation.size;
  if (slab.idle()) {
    stats_.idle_bytes += slab.size;
    trim_locked(cache_limit_);
  }
}

void Pool::seal() {
  std::lock_guard<std::mutex> lock(mutex_);
  sealed_ = true;
  cache_limit_ = 0;
  trim_locked(0);
  stopped_.notify_all();
}

void Pool::wait_sealed() {
  std::unique_lock<std::mutex> lock(mutex_);
  stopped_.wait(lock, [this] { return sealed_; });
}

bool Pool::sealed() const {
  std::lock_guard<std::mutex> lock(mutex_);
  return sealed_;
}

PoolStats Pool::stats() const {
  std::lock_guard<std::mutex> lock(mutex_);
  return stats_;
}

std::size_t Pool::trim(std::size_t keep_bytes) {
  std::lock_guard<std::mutex> lock(mutex_);
  return trim_locked(keep_bytes);
}

std::size_t Pool::trim_locked(std::size_t keep_bytes) noexcept {
  const std::size_t before = stats_.reserved_bytes;
  auto it = slabs_.begin();
  while (it != slabs_.end() && stats_.idle_bytes > keep_bytes) {
    if (it->idle()) {
      stats_.idle_bytes -= it->size;
      stats_.reserved_bytes -= it->size;
      ++stats_.slab_evictions;
      it = slabs_.erase(it);
    } else {
      ++it;
    }
  }
  return before - stats_.reserved_bytes;
}

} // namespace aigpu::b2::detail

namespace aigpu::b2 {

Buffer::Buffer(std::shared_ptr<detail::Allocation> owner, std::size_t offset,
               std::size_t bytes) noexcept
    : owner_(std::move(owner))
    , offset_(offset)
    , size_(bytes) {}

Buffer Buffer::slice(std::size_t offset, std::size_t bytes) const {
  detail::require(owner_ != nullptr, Code::invalid_handle, "empty buffer");
  detail::require(active(), Code::retired, "retired allocation");
  detail::check_range(size_, offset, bytes);
  return Buffer(owner_, offset_ + offset, bytes);
}

std::size_t Buffer::size() const noexcept {
  return owner_ ? size_ : 0;
}

std::size_t Buffer::offset() const noexcept {
  return owner_ ? offset_ : 0;
}

std::uint64_t Buffer::allocation_id() const noexcept {
  return owner_ ? owner_->id : 0;
}

bool Buffer::active() const noexcept {
  return owner_ && owner_->active();
}

bool Buffer::overlaps(const Buffer& other) const noexcept {
  return owner_ && owner_ == other.owner_
      && offset_ < other.offset_ + other.size_ && other.offset_ < offset_ + size_;
}

bool Buffer::contains(const Buffer& other) const noexcept {
  return owner_ && owner_ == other.owner_ && offset_ <= other.offset_
      && other.offset_ + other.size_ <= offset_ + size_;
}

} // namespace aigpu::b2
