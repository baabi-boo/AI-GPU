// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dispatch.hpp"

namespace aigpu::ccl::resident::abi {

struct Address {
  uint64_t tensor;
  uint64_t arena;
};

/// Find the interval containing an index. Restrict search to nonempty
/// regions and guard the selected addresses against slice boundaries.
inline bool locate(const Mapping* table, uint32_t entries, uint64_t index,
                   unsigned scalar_bytes, unsigned wire_bytes,
                   uint64_t tensor_size, uint64_t arena_size, Address& address) {
  if (!entries || !scalar_bytes || !wire_bytes) {
    return false;
  }
  uint32_t first = 0;
  uint32_t last = entries;
  while (last - first > 1) {
    const auto middle = first + (last - first) / 2;
    if (index < table[middle].first) {
      last = middle;
    } else {
      first = middle;
    }
  }
  const auto& part = table[first];
  if (index < part.first || !part.row || part.column >= part.row
      || part.stride < part.row || part.arena > arena_size || part.origin > tensor_size) {
    return false;
  }
  const auto local = index - part.first;
  if (local >= (arena_size - part.arena) / wire_bytes
      || local > (UINT64_MAX - part.column) / scalar_bytes) {
    return false;
  }
  const auto position = part.column + local * scalar_bytes;
  const auto row = position / part.row;
  const auto column = position % part.row;
  if (row > (tensor_size - part.origin) / part.stride || scalar_bytes > part.row - column) {
    return false;
  }
  const auto start = part.origin + row * part.stride;
  if (column > tensor_size - start || scalar_bytes > tensor_size - start - column) {
    return false;
  }
  address.tensor = start + column;
  address.arena = part.arena + local * wire_bytes;
  return true;
}

} // namespace aigpu::ccl::resident::abi
