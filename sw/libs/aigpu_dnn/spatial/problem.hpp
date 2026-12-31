// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "walk.hpp"
#include "../batch/contract.hpp"

namespace aigpu::dnn::spatial {

/// Derived models choose when they require the adjoint relation and
/// whether to flip the tensor domains. Slot numbering is shared so all
/// operators can use the same table builder and extent reporting.
template <typename Config, size_t Count, uint32_t Required, size_t Work>
struct Problem : batch::Contract<Config, Count, Required, Work, 1, 1, 1> {
  using Base = batch::Contract<Config, Count, Required, Work, 1, 1, 1>;
  static constexpr size_t Map = 0;
  static constexpr size_t Starts = 1;
  static constexpr size_t Edges = 2;
  static_assert(Work > Edges);
  static constexpr size_t Result = Base::outputs;
  static constexpr size_t Upstream = Base::inputs + Count;
  static constexpr size_t Enabled = Base::controls;

  static size_t table_count(const Grid& grid, size_t slot) {
    switch (slot) {
    case Map:
      return grid.edges;
    case Starts:
      return grid.rows;
    case Edges:
      return grid.inverse_table ? grid.edges : 0;
    default:
      return 0;
    }
  }

  template <typename Model, typename Sizes>
  static void window_sizes(const batch::Layout<Model>& layout, const Grid& grid, Sizes& sizes) {
    grid.extents(sizes.output);
    sizes.indexed = grid.indexed;
    sizes.index_bytes = layout.section(Map).bytes + layout.section(Starts).bytes
                      + layout.section(Edges).bytes;
  }
};

/// The walker binds tables exactly once per worker. A tensor's
/// physical layout is independent of the order of spatial traversal.
template <typename Model>
Status bind(const batch::Frame<Model>& data, Walk& walk) {
  return Walk::open(data.model.geometry(), Tables::at(data), walk);
}

} // namespace aigpu::dnn::spatial
