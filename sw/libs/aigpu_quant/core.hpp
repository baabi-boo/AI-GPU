// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <stddef.h>
#include <stdint.h>

namespace aigpu::kernels {

enum class Status : uint8_t {
  ok,
  invalid_shape,
  invalid_layout,
  invalid_argument,
  unsupported,
  insufficient_storage,
  misaligned,
  overflow,
  overlap,
  nonfinite,
  malformed,
  wrong_order,
  incomplete,
  rejected
};

/// A stable diagnostic for host callers. Kernels may return just the enum.
inline const char* describe(Status status) {
  switch (status) {
  case Status::ok:
    return "success";
  case Status::invalid_shape:
    return "empty or incompatible extents";
  case Status::invalid_layout:
    return "invalid layout or stride";
  case Status::invalid_argument:
    return "invalid argument";
  case Status::unsupported:
    return "unsupported operation or format";
  case Status::insufficient_storage:
    return "buffer is absent or too small";
  case Status::misaligned:
    return "misaligned buffer";
  case Status::overflow:
    return "arithmetic or address overflow";
  case Status::overlap:
    return "overlapping buffers";
  case Status::nonfinite:
    return "nonfinite floating-point value";
  case Status::malformed:
    return "invalid encoded data";
  case Status::wrong_order:
    return "unexpected step or identity";
  case Status::incomplete:
    return "missing contributions";
  case Status::rejected:
    return "backend or result rejected";
  }
  return "unknown status";
}

template <typename T>
constexpr T minimum(T a, T b) {
  return a < b ? a : b;
}

template <typename T>
constexpr T maximum(T a, T b) {
  return a > b ? a : b;
}

constexpr size_t ceil_div(size_t n, size_t d) {
  return n / d + (n % d != 0);
}

inline bool checked_mul(size_t a, size_t b, size_t& product) {
  if (a != 0 && b > SIZE_MAX / a) {
    return false;
  }
  product = a * b;
  return true;
}

inline bool checked_add(size_t a, size_t b, size_t& sum) {
  if (b > SIZE_MAX - a) {
    return false;
  }
  sum = a + b;
  return true;
}

inline bool checked_align(size_t size, size_t alignment, size_t& aligned) {
  if (alignment == 0) {
    return false;
  }
  size_t tail = size % alignment;
  return checked_add(size, tail == 0 ? 0 : alignment - tail, aligned);
}

struct Region {
  uintptr_t start = 0;
  size_t bytes = 0;

  bool overlaps(Region other) const {
    if (bytes == 0 || other.bytes == 0) {
      return false;
    }
    if (start <= other.start) {
      return other.start - start < bytes;
    }
    return start - other.start < other.bytes;
  }
};

/// Non-owning element span. Validation bounds the accessed prefix only.
template <typename T>
struct Span {
  T* data = nullptr;
  size_t size = 0;

  T& operator[](size_t i) const {
    return data[i];
  }

  Span<const T> read_only() const {
    return {data, size};
  }

  bool empty() const {
    return size == 0;
  }

  Status check(size_t count) const {
    if (count == 0) {
      return Status::ok;
    }
    if (size < count || data == nullptr) {
      return Status::insufficient_storage;
    }
    uintptr_t address = reinterpret_cast<uintptr_t>(data);
    if (address % alignof(T) != 0) {
      return Status::misaligned;
    }
    size_t bytes;
    if (!checked_mul(count, sizeof(T), bytes) || bytes - 1 > UINTPTR_MAX - address
        || bytes > PTRDIFF_MAX) {
      return Status::overflow;
    }
    return Status::ok;
  }

  Region region(size_t count) const {
    return {reinterpret_cast<uintptr_t>(data), count * sizeof(T)};
  }

  /// Caller must first validate the accessed prefix including the offset.
  Span<T> slice(size_t offset, size_t count) const {
    return {offset == 0 ? data : data + offset, count};
  }
};

template <typename T, size_t N>
constexpr Span<T> view(T (&storage)[N]) {
  return {storage, N};
}

enum class Layout : uint8_t { row_major, column_major };

inline bool valid_layout(Layout layout) {
  return layout == Layout::row_major || layout == Layout::column_major;
}

/// A matrix uses leading dimensions in elements and includes internal padding.
template <typename T>
struct Matrix {
  Span<T> storage;
  size_t rows = 0;
  size_t cols = 0;
  size_t stride = 0;
  Layout layout = Layout::row_major;

  size_t lines() const {
    return layout == Layout::row_major ? rows : cols;
  }

  size_t width() const {
    return layout == Layout::row_major ? cols : rows;
  }

  size_t offset(size_t row, size_t col) const {
    return layout == Layout::row_major ? row * stride + col : col * stride + row;
  }

  T& operator()(size_t row, size_t col) const {
    return storage[offset(row, col)];
  }

  Matrix<const T> read_only() const {
    return {storage.read_only(), rows, cols, stride, layout};
  }

  Matrix<T> transpose() const {
    Layout other = layout == Layout::row_major ? Layout::column_major : Layout::row_major;
    if (!valid_layout(layout)) {
      other = layout;
    }
    return {storage, cols, rows, stride, other};
  }

  Status check() const {
    if (rows == 0 || cols == 0) {
      return Status::invalid_shape;
    }
    if (!valid_layout(layout) || stride < width()) {
      return Status::invalid_layout;
    }
    size_t prefix;
    size_t count;
    if (!checked_mul(lines() - 1, stride, prefix) || !checked_add(prefix, width(), count)) {
      return Status::overflow;
    }
    return storage.check(count);
  }

  size_t elements() const {
    return (lines() - 1) * stride + width();
  }

  Region region() const {
    return storage.region(elements());
  }

  Status window(size_t first_row, size_t first_col, size_t height, size_t width,
                Matrix<T>& submatrix) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    if (first_row >= rows || first_col >= cols || height == 0 || width == 0
        || height > rows - first_row || width > cols - first_col) {
      return Status::invalid_shape;
    }
    size_t begin = offset(first_row, first_col);
    Matrix<T> tile{{storage.data + begin, storage.size - begin}, height, width, stride, layout};
    tile.storage.size = tile.elements();
    submatrix = tile;
    return Status::ok;
  }
};

template <typename T>
constexpr Matrix<T> contiguous(Span<T> storage, size_t rows, size_t cols,
                               Layout layout = Layout::row_major) {
  return {storage, rows, cols, layout == Layout::row_major ? cols : rows, layout};
}

inline bool finite(float x) {
  return __builtin_isfinite(x);
}

inline float magnitude(float x) {
  return __builtin_fabsf(x);
}

/// A checked contiguous interval assigned to one worker, including empty tails.
struct Interval {
  size_t begin;
  size_t end;
};

inline Status partition(size_t count, size_t workers, size_t worker, Interval& part) {
  if (workers == 0 || worker >= workers) {
    return Status::invalid_argument;
  }
  size_t regular = count / workers;
  size_t extra = count % workers;
  size_t begin = worker * regular + minimum(worker, extra);
  part = {begin, begin + regular + (worker < extra)};
  return Status::ok;
}

} // namespace aigpu::kernels
