// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "int8.hpp"

namespace aigpu::blas::cold {

constexpr size_t tile_rows = 4;
constexpr size_t tile_cols = 4;
constexpr size_t tile_depth = 16;
constexpr size_t image_bytes = 128;
constexpr size_t stored_bytes = 151;
constexpr size_t response_bytes = 200;
constexpr size_t max_tiles = 512;
constexpr size_t max_pairs = max_tiles / 2;
constexpr size_t max_operand_bytes = max_tiles * 192;

struct Tile {
  size_t first_row = 0;
  size_t first_col = 0;
  size_t first_depth = 0;
  size_t rows = 0;
  size_t cols = 0;
  size_t depth = 0;

  bool dummy() const {
    return depth == 0;
  }

  size_t useful_ops() const {
    return 2 * rows * cols * depth;
  }
};

struct Image {
  uint8_t bytes[image_bytes];
};

struct Member {
  uint8_t bytes[stored_bytes];
};

/// One deterministic stored DEFLATE block in a gzip member.
Member store(const Image& source);

struct Cost {
  size_t useful_tiles;
  size_t padding_tiles;
  size_t useful_ops;
  size_t padded_ops;
  size_t input_bytes;
  size_t framed_bytes;
};

/// A bounded transfer plan independent of the selected host transport.
class Plan {
public:
  static Status create(SignedProduct operands, Plan& plan);

  size_t pairs() const {
    return kernels::ceil_div(tiles_, 2);
  }

  size_t tiles() const {
    return tiles_;
  }

  size_t workspace_cells() const {
    return product_.m() * product_.n();
  }

  SignedProduct operands() const {
    return product_;
  }

  Cost cost() const;

  /// Map a slot number to its logical rectangle. The only dummy is a final odd tail.
  Status locate(size_t slot, Tile& tile) const;

  /// Pack either a valid logical rectangle or the mandatory zero dummy.
  Status pack(size_t slot, Image& image) const;

private:
  SignedProduct product_{};
  size_t tiles_ = 0;
};

struct Record {
  int32_t cells[tile_rows * tile_cols];
};

struct Results {
  Record first;
  Record second;
};

/// Decode only a complete pair with both fixed endpoint identities.
Status decode_pair(Span<const uint8_t> bytes, Results& output);

struct Ticket {
  uint64_t generation;
  uint32_t pair;
};

struct Request {
  Ticket ticket;
  Member first;
  Member second;
};

struct Failure {
  Status reason = Status::ok;
  Ticket ticket{};
  size_t slot = SIZE_MAX;
  size_t row = SIZE_MAX;
  size_t col = SIZE_MAX;
  size_t first_depth = 0;
  int32_t expected = 0;
  int32_t observed = 0;
};

/// Single-owner, out-of-order coordinator for non-reused, reset-delimited pairs.
class Reduction {
public:
  Reduction() = default;
  Reduction(const Reduction&) = delete;
  Reduction& operator=(const Reduction&) = delete;

  /// Exclusive workspace holds unpublished signed accumulators for the whole matrix.
  Status begin(Plan plan, uint64_t generation, Span<int32_t> workspace);

  /// Issue a pair once. The caller binds its ticket to the unique transport instance.
  Status issue(size_t pair, Request& request);

  /// The caller must check transport success and its own event evidence first.
  Status receive(Ticket ticket, Span<const uint8_t> response);

  /// Reject the entire outstanding workload after a transport failure.
  Status reject(Ticket ticket);

  Failure failure() const {
    return failure_;
  }

  size_t remaining() const {
    return plan_.pairs() - paid_;
  }

  /// Copy the complete signed result without conversion. No partial publication.
  Status finish(Matrix<int32_t> output) const;

  /// Apply a checked projection after every native contribution arrived.
  template <typename T, typename Projection>
  Status finish(Matrix<T> output, const Projection& projection,
                const Compensation& compensation = {}) const {
    Status status = ready();
    if (status != Status::ok) {
      return status;
    }
    status = plan_.operands().check_output(output);
    if (status != Status::ok) {
      return status;
    }
    if (compensation.depth != 0 && compensation.depth != plan_.operands().k()) {
      return Status::invalid_shape;
    }
    return projection.apply(accum_.read_only(), output, compensation);
  }

private:
  class Tickets {
  public:
    bool contains(size_t pair) const {
      return (bits_[pair / 64] & (uint64_t{1} << (pair % 64))) != 0;
    }

    void mark(size_t pair) {
      bits_[pair / 64] |= uint64_t{1} << (pair % 64);
    }

  private:
    uint64_t bits_[kernels::ceil_div(max_pairs, 64)]{};
  };

  Status ready() const;
  bool valid(Ticket ticket) const;
  Status stop(Ticket ticket, Status status);
  Status verify(Ticket ticket, size_t slot, const Record& record, Tile& tile);
  void add(Tile tile, const Record& record);

  Plan plan_;
  uint64_t generation_ = 0;
  Matrix<int32_t> accum_{};
  Tickets issued_;
  Tickets received_;
  size_t paid_ = 0;
  Failure failure_{};
};

} // namespace aigpu::blas::cold
