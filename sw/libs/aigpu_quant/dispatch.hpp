// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "core.hpp"

namespace aigpu::kernels {

/// A caller-owned device allocation or an exact byte slice of one.
struct alignas(8) Buffer {
  uint64_t address = 0;
  uint64_t bytes = 0;

  bool absent() const {
    return bytes == 0 && address == 0;
  }

  Status check(size_t minimum_bytes, size_t alignment = 1) const {
    if (minimum_bytes == 0) {
      return absent() ? Status::ok : Status::invalid_argument;
    }
    if (address == 0 || bytes < minimum_bytes) {
      return Status::insufficient_storage;
    }
    if (alignment == 0 || address % alignment != 0) {
      return Status::misaligned;
    }
    if (address > UINTPTR_MAX || bytes > PTRDIFF_MAX || bytes - 1 > UINTPTR_MAX - address) {
      return Status::overflow;
    }
    return Status::ok;
  }

  Region region() const {
    return {static_cast<uintptr_t>(address), static_cast<size_t>(bytes)};
  }

  template <typename T>
  Span<T> as() const {
    return {reinterpret_cast<T*>(static_cast<uintptr_t>(address)), static_cast<size_t>(bytes / sizeof(T))};
  }

  Status subrange(size_t offset, size_t count, Buffer& result) const {
    Status status = check(1);
    if (status != Status::ok) {
      return status;
    }
    if (count == 0 || offset > bytes || count > bytes - offset) {
      return Status::insufficient_storage;
    }
    result = {address + offset, count};
    return Status::ok;
  }
};

/// One completion record per logical worker. Zero marks a missing report.
struct alignas(8) Dispatch {
  Buffer reports;
  uint32_t blocks = 0;
  uint32_t lanes = 0;

  uint32_t workers() const {
    return blocks * lanes;
  }

  Status check() const {
    if (blocks == 0 || lanes == 0) {
      return Status::invalid_shape;
    }
    size_t bytes;
    if (blocks > UINT32_MAX / lanes || !checked_mul(workers(), sizeof(uint32_t), bytes)) {
      return Status::overflow;
    }
    return reports.check(bytes, alignof(uint32_t));
  }

  bool matches(uint32_t blocks_x, uint32_t blocks_y, uint32_t blocks_z,
               uint32_t threads_x, uint32_t threads_y, uint32_t threads_z) const {
    return blocks_x == blocks && threads_x == lanes
        && blocks_y == 1 && blocks_z == 1 && threads_y == 1 && threads_z == 1;
  }

  static constexpr uint32_t word(Status status) {
    return 0xa16e0000u | static_cast<uint32_t>(status);
  }

  void report(size_t worker, Status status) const {
    reports.as<uint32_t>()[worker] = word(status);
  }

  /// Check a complete readback before using any output from the launch.
  Status collect(Span<const uint32_t> readback, uint32_t& first_failure) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    status = readback.check(workers());
    if (status != Status::ok) {
      return status;
    }
    for (uint32_t i = 0; i < workers(); ++i) {
      uint32_t value = readback[i];
      if (value != word(Status::ok)) {
        first_failure = i;
        if (value == 0) {
          return Status::incomplete;
        }
        if ((value & 0xffffff00u) != word(Status::ok) || value > word(Status::rejected)) {
          return Status::malformed;
        }
        return static_cast<Status>(value & 255u);
      }
    }
    first_failure = workers();
    return Status::ok;
  }
};

static_assert(sizeof(Buffer) == 16 && sizeof(Dispatch) == 24);

} // namespace aigpu::kernels
