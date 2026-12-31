// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "bins.hpp"

namespace aigpu::dnn::roi::detail {

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::Result);
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Layout layout = Layout::bind(data);
    auto pooled = data.temporary(Pooled);
    auto winner = data.temporary(Winner);
    Region region;
    size_t previous = SIZE_MAX;
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t box, channel, position;
      layout.target.decode(i, box, channel, position);
      if (box != previous) {
        Status status = Region::read(data, box, region);
        if (status != Status::ok) {
          return status;
        }
        previous = box;
      }
      Cell cell = layout.cell(box, channel, position);
      Bin bin;
      Status status = bin.open(data.model, layout, region, cell);
      Selection selected;
      if (status == Status::ok) {
        status = bin.read(data, layout, region, channel, selected);
      }
      if (status != Status::ok) {
        return status;
      }
      if (winner.data) {
        winner[i] = bin.count ? double(selected.index) : -1;
      }
      double value = selected.result(data.model.maximum(), bin.count);
      if (pooled.data) {
        pooled[i] = value;
      }
      double result = bin.count ? value * layout.weight(cell) : 0;
      status = data.write(Model::Result, i, result, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Every region may target the same source plane. Assigning the
/// transpose by plane keeps the order independent of scheduling.
struct Images {
  static bool required(const Model& m) {
    return m.wants(AIGPU_ROI_X);
  }

  static size_t tasks(const Model& m) {
    return size_t(m.config.batches) * m.config.channels;
  }

  static size_t elements(const Model& m) {
    return m.operand_count(AIGPU_ROI_X);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Layout layout = Layout::bind(data);
    auto buffer = data.temporary(Scatter);
    for (size_t plane = range.begin; plane < range.end; ++plane) {
      size_t batch = plane / layout.source.channels;
      size_t input = plane % layout.source.channels;
      spatial::Accumulator accumulator;
      Status status = accumulator.clear(buffer, plane, layout.source.spatial);
      if (status == Status::ok) {
        status = reduce(data, layout, batch, input, accumulator);
      }
      if (status != Status::ok) {
        return status;
      }
      for (size_t site = 0; site < layout.source.spatial; ++site) {
        double value;
        status = accumulator.read(site, value);
        if (status == Status::ok) {
          size_t i = layout.source.offset(batch, input, site);
          status = data.write(Model::derivative(AIGPU_ROI_X), i, value, metrics);
        }
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  static Status reduce(const Data& data, const Layout& layout, size_t batch, size_t input,
                       spatial::Accumulator& accumulator) {
    size_t channel = layout.output(input);
    Interval bins = layout.bins(input);
    for (size_t r = 0; r < data.model.config.regions; ++r) {
      Region region;
      Status status = Region::read(data, r, region);
      if (status != Status::ok) {
        return status;
      }
      if (!region.active || region.batch != batch) {
        continue;
      }
      for (size_t p = bins.begin; p < bins.end; ++p) {
        Bin bin;
        status = bin.open(data.model, layout, region, layout.cell(r, channel, p));
        if (status == Status::ok) {
          size_t index = layout.target.offset(r, channel, p);
          status = bin.scatter(data, layout, region, index, accumulator);
        }
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }
};

/// Reduce a group of channels into one offset and gate derivative
/// and one partial box derivative. All zero records are written even
/// for masked geometry, so the reduction needs no sentinel handling.
struct Parameters {
  static bool required(const Model& m) {
    return m.slopes() || m.wants(AIGPU_ROI_WEIGHT);
  }

  static size_t tasks(const Model& m) {
    return m.geometry().fields;
  }

  static size_t elements(const Model& m) {
    return m.count(Model::derivative(AIGPU_ROI_WEIGHT)) + m.count(Model::derivative(AIGPU_ROI_OFFSET));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Layout layout = Layout::bind(data);
    auto preactivation = data.temporary(Pooled);
    auto upstream = data.source(Model::Upstream);
    for (size_t i = range.begin; i < range.end; ++i) {
      Cell cell = layout.decode(i);
      Region region;
      Bin bin;
      Status status = Region::read(data, cell.region, region);
      if (status == Status::ok) {
        status = bin.open(data.model, layout, region, cell);
      }
      if (status != Status::ok) {
        return status;
      }
      Interval channels = layout.channels(cell);
      Total multiplier;
      Jacobian jacobian;
      if (bin.count) {
        for (size_t channel = channels.begin; channel < channels.end; ++channel) {
          size_t index = layout.target.offset(cell.region, channel, cell.bin);
          if (preactivation.data) {
            ffn::multiply(multiplier, preactivation[index], upstream[index]);
          }
          if (data.model.slopes()) {
            status = bin.reverse(data, layout, region, channel, index, jacobian);
            if (status != Status::ok) {
              return status;
            }
          }
        }
      }
      if (preactivation.data) {
        double result = bin.count ? multiplier.value() * layout.multiplier(cell) : 0;
        status = data.write(Model::derivative(AIGPU_ROI_WEIGHT), i, result, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
      status = jacobian.store(data, layout, cell, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Boxes {
  static bool required(const Model& m) {
    return m.wants(AIGPU_ROI_BOXES);
  }

  static size_t tasks(const Model& m) {
    return m.operand_count(AIGPU_ROI_BOXES);
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Geometry g = data.model.geometry();
    size_t slice = g.fields / data.model.config.regions;
    auto values = data.temporary(Partials);
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t region = i / g.columns;
      size_t column = i % g.columns;
      Total sum;
      // The first coordinate is the discrete input batch index.
      if (column) {
        size_t begin = region * slice;
        for (size_t j = begin; j < begin + slice; ++j) {
          size_t index = j * (g.columns - 1) + column - 1;
          sum.merge({values[2 * index], values[2 * index + 1]});
        }
      }
      Status status = data.write(Model::derivative(AIGPU_ROI_BOXES), i, sum.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::roi::detail

namespace aigpu::dnn::roi {

using Prepare = batch::Pass<Model, detail::Prepare>;
using Forward = batch::Pass<Model, detail::Forward>;
using Images = batch::Pass<Model, detail::Images>;
using Parameters = batch::Pass<Model, detail::Parameters>;
using Boxes = batch::Pass<Model, detail::Boxes>;

} // namespace aigpu::dnn::roi
