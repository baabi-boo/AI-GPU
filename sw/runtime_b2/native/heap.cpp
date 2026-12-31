// SPDX-License-Identifier: Apache-2.0
#include "heap.hpp"

namespace aigpu::b2::native::impl {

Heap::Heap(Device device, const PoolOptions& options, std::size_t bytes, std::uint64_t id)
    : id(id)
    , page_bytes(options.page_bytes)
    , backing_bytes(checked_add(bytes, page_bytes - 1))
    , available_(bytes) {
  const auto pages = bytes / page_bytes;
  require(pages <= tree_.max_size() / 2, Code::out_of_range, "native heap metadata too large");
  tree_.resize(pages * 2);
  for (auto width = pages; width != 0; width >>= 1) {
    std::fill_n(tree_.begin() + width, width, height_ + 1);
    if (width > 1) {
      ++height_;
    }
  }
  auto backing = device.allocate(backing_bytes, options.placement);
  const auto gap = (std::uint64_t(0) - backing.address()) & (page_bytes - 1);
  storage = backing.slice(gap, bytes);
}

HeapInfo Heap::info() const noexcept {
  const auto largest = tree_[1] ? page_bytes << (tree_[1] - 1) : 0;
  return {id, storage.size(), available_, largest, live_};
}

void Heap::propagate(std::size_t node, std::uint8_t order) noexcept {
  while (node > 1) {
    const auto own = tree_[node];
    const auto sibling = tree_[node ^ 1];
    node >>= 1;
    const auto full = order + 1;
    tree_[node] = (own == full && sibling == full) ? full + 1 : std::max(own, sibling);
    ++order;
  }
}

Block Heap::acquire(std::uint8_t order) noexcept {
  std::size_t node = 1;
  std::size_t start = 0;
  auto size = storage.size();
  for (auto depth = height_; depth > order; --depth) {
    node *= 2;
    size /= 2;
    const auto left = tree_[node];
    const auto right = tree_[node + 1];
    // Descending into the smaller fitting subtree preserves large buddies.
    if (left <= order || (right > order && right < left)) {
      ++node;
      start += size;
    }
  }

  tree_[node] = 0;
  propagate(node, order);
  ++live_;
  available_ -= size;
  return {start, node, order};
}

void Heap::release(Block block) noexcept {
  tree_[block.node] = block.order + 1;
  propagate(block.node, block.order);
  --live_;
  available_ += page_bytes << block.order;
}

Lease::~Lease() {
  if (heap) {
    pool->release(*this);
  }
}

} // namespace aigpu::b2::native::impl
