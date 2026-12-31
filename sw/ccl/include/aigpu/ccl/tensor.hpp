// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/host.hpp>

namespace aigpu::ccl {

using Shape = std::vector<std::size_t>;
constexpr std::size_t max_dimensions = 8;

/// Tensors are contiguous, row-major and always use one element type.
/// Shape is the full tensor shape (before splitting or after gathering).
/// For all_to_all each rank has different extents, so put zero on the
/// exchanged axis. Lengths are in axis units, source-major for all_to_all.
/// For gather/scatter an empty lengths list requests equal partitions.
struct TensorRequest {
  Operation operation;
  Type type;
  Shape shape;
  std::size_t axis = 0;
  Shape lengths{};
  Reduction reduction = Reduction::sum;
  Overflow overflow = Overflow::saturate;
  Rank root = 0;
  Rank destination = 0;

  static TensorRequest all_reduce(Type type, Shape shape, Reduction reduction = Reduction::sum,
                                  Overflow overflow = Overflow::saturate);
  static TensorRequest all_gather(Type type, Shape shape, std::size_t axis, Shape lengths = {});
  static TensorRequest reduce_scatter(Type type, Shape shape, std::size_t axis, Shape lengths = {},
                                      Reduction reduction = Reduction::sum,
                                      Overflow overflow = Overflow::saturate);
  static TensorRequest all_to_all_v(Type type, Shape shape, std::size_t axis, Shape lengths);

  /// Lower the tensor geometry to the rank-major scalar operation.
  Request lower(Rank ranks) const;
};

/// One rectangular region of a contiguous array, without the last-row
/// gap. Consecutive rows are separated by TensorLayout::stride_bytes().
struct Region {
  std::size_t packed_offset;
  std::size_t first_byte;
  std::size_t rows;
  std::size_t row_bytes;
};

struct Run {
  std::size_t offset;
  std::size_t bytes;
};

/// The address mapping between the row-major tensor and the rank-major
/// concatenation of rectangular peer groups used on the wire. Offsets are
/// in bytes. A missing operand has empty shape. Empty shards retain rank.
class TensorLayout final {
public:
  const Shape& shape() const noexcept;
  std::size_t bytes() const noexcept;
  std::size_t stride_bytes() const noexcept;
  const std::vector<Region>& regions() const noexcept;
  bool contiguous() const noexcept;

  /// Locate the contiguous run containing a given packed byte. The
  /// returned length runs from that byte through the end of the run.
  Run locate(std::size_t packed_offset) const;
  Bytes pack(Input row_major) const;
  Bytes unpack(Input packed) const;

private:
  friend class TensorPlan;
  TensorLayout(const TensorRequest& request, Rank ranks, Rank rank, bool input);
  Bytes rearrange(Input source, bool pack) const;

  Shape shape_;
  std::size_t bytes_ = 0;
  std::size_t stride_ = 0;
  std::vector<Region> regions_;
};

namespace detail {
struct TensorProgram;
}

/// A reusable mapping and schedule. Execution packs and unpacks segments
/// directly to and from rank workspaces, including cuts inside a row.
/// No additional full-size tensor staging is required.
class TensorPlan final {
public:
  static TensorPlan compile(const Topology& topology, TensorRequest request, Options options = {});
  const Plan& plan() const;
  const TensorRequest& request() const;
  const TensorLayout& input(Rank rank) const;
  const TensorLayout& output(Rank rank) const;
  const Layout& layout() const;

private:
  explicit TensorPlan(std::shared_ptr<const detail::TensorProgram> program);
  const detail::TensorProgram& checked() const;
  std::shared_ptr<const detail::TensorProgram> program_;
};

Statistics execute(const TensorPlan& plan, const std::vector<Binding>& bindings);
std::vector<Result> execute(const TensorPlan& plan, const std::vector<Bytes>& inputs);

} // namespace aigpu::ccl
