// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "coordinates.hpp"

namespace aigpu::dnn::roi::detail {

/// The table shares all corner addresses among channels of a field
/// group, even when a different channel serves every spatial bin.
struct Stencil {
  bool outside = false;
  spatial::LinearPair pairs[dimensions];

  Status make(const Model& model, const Point& p) {
    const auto& c = model.config;
    if (!c.rank || c.rank > dimensions) {
      return Status::invalid_shape;
    }
    outside = false;
    for (size_t d = 0; d < c.rank; ++d) {
      Status status = Coordinate::axis(p.pixel[d], c.input[d], c.boundary, pairs[d], outside);
      if (status != Status::ok || outside) {
        return status;
      }
    }
    return Status::ok;
  }

  static Status address(Span<double> buffer, const Geometry& g, size_t field, size_t sample,
                        size_t capacity, Span<double>& row) {
    if (!capacity || sample >= capacity || field >= g.fields) {
      return Status::invalid_argument;
    }
    size_t width = g.row_cells;
    if (width <= 1 || !buffer.data || field >= buffer.size / width / capacity) {
      return Status::insufficient_storage;
    }
    row = {buffer.data + (field * capacity + sample) * width, width};
    return Status::ok;
  }

  Status save(Span<double> row, size_t rank) const {
    if (!rank || rank > dimensions || !row.data || row.size != 1 + rank * spatial::LinearPair::cells) {
      return Status::insufficient_storage;
    }
    row[0] = outside;
    if (!outside) {
      Span<double> entries{row.data + 1, row.size - 1};
      for (size_t d = 0; d < rank; ++d) {
        Status status = pairs[d].save(entries, d);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

  Status load(Span<double> row, const Config& c) {
    size_t rank = c.rank;
    if (!rank || rank > dimensions || !row.data || row.size != 1 + rank * spatial::LinearPair::cells) {
      return Status::insufficient_storage;
    }
    if (row[0] != 0 && row[0] != 1) {
      return Status::malformed;
    }
    outside = row[0] == 1;
    if (!outside) {
      Span<double> entries{row.data + 1, row.size - 1};
      for (size_t d = 0; d < rank; ++d) {
        Status status = spatial::LinearPair::load(entries, d, c.input[d], pairs[d]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }
};

/// An interpolated sample can be read, scattered, or differentiated
/// with respect to a box. Only the latter requires the local coordinates
/// as well as the pixel stencil.
class Sample {
public:
  Status open(const Data& data, const Layout& layout, const Region& region,
              Cell cell, size_t index, bool coordinates) {
    ready_ = false;
    Stencil stencil;
    auto table = data.temporary(Table);
    if (!table.data || coordinates) {
      Status status = Point::evaluate(data.model, layout, region, cell, index, point_);
      if (status != Status::ok) {
        return status;
      }
    }
    Status status;
    if (table.data) {
      Span<double> row;
      status = Stencil::address(table, layout.geometry, layout.index(cell), index,
                                data.model.config.sample_limit, row);
      if (status == Status::ok) {
        status = stencil.load(row, data.model.config);
      }
    } else {
      status = stencil.make(data.model, point_);
    }
    if (status != Status::ok) {
      return status;
    }
    outside_ = stencil.outside;
    if (!outside_) {
      status = footprint_.compose(stencil.pairs, layout.rank);
    }
    ready_ = status == Status::ok;
    coordinates_ = coordinates;
    return status;
  }

  Status read(const Data& data, const Layout& layout, const Region& region, size_t channel,
              size_t bin, spatial::Interpolation& result) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    if (outside_) {
      result = {};
      return Status::ok;
    }
    auto image = data.source(Model::source(AIGPU_ROI_X));
    return footprint_.gather(image, layout.source, region.batch, layout.input(channel, bin),
                             coordinates_, result);
  }

  Status scatter(spatial::Accumulator& output, double upstream) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    return outside_ ? Status::ok : footprint_.scatter(output, upstream);
  }

  Status differentiate(const Model& model, const Region& region,
                       const spatial::Interpolation& x, double upstream, Jacobian& jacobian) const {
    if (!ready_ || !coordinates_) {
      return Status::wrong_order;
    }
    if (!outside_) {
      jacobian.accumulate(model, region, point_, x, upstream);
    }
    return Status::ok;
  }

private:
  spatial::Linear footprint_;
  Point point_;
  bool ready_ = false;
  bool outside_ = false;
  bool coordinates_ = false;
};

struct Prepare {
  static bool required(const Model& m) {
    return m.flag(AIGPU_ROI_TABLE);
  }

  static size_t tasks(const Model& m) {
    return m.geometry().fields;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    auto layout = Layout::bind(data);
    auto buffer = data.temporary(Table);
    size_t capacity = data.model.config.sample_limit;
    for (size_t i = range.begin; i < range.end; ++i) {
      Cell cell = layout.decode(i);
      Region region;
      Status status = Region::read(data, cell.region, region);
      if (status != Status::ok) {
        return status;
      }
      if (!region.active) {
        continue;
      }
      for (size_t index = 0; index < region.count; ++index) {
        Span<double> row;
        status = Stencil::address(buffer, layout.geometry, i, index, capacity, row);
        if (status != Status::ok) {
          return status;
        }
        Point p;
        Stencil stencil;
        status = Point::evaluate(data.model, layout, region, cell, index, p);
        if (status == Status::ok) {
          status = stencil.make(data.model, p);
        }
        if (status == Status::ok) {
          status = stencil.save(row, layout.rank);
        }
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::roi::detail
