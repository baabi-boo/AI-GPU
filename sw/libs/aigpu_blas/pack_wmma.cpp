// SPDX-License-Identifier: Apache-2.0
#include "pack_wmma.hpp"
#include "pack_layout.hpp"

#include "../aigpu_quant/quantize.hpp"

#include <utility>

namespace aigpu::blas::wmma {
namespace {

static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__);

uint32_t expand(Format format, uint32_t code) {
  return format == Format::tf32 ? code << 13 : code;
}

uint32_t extract(const Words& words, size_t element, size_t bits) {
  size_t lanes = 32 / bits;
  uint32_t mask = bits == 32 ? UINT32_MAX : (1u << bits) - 1;
  return (words[element / lanes] >> ((element % lanes) * bits)) & mask;
}

} // namespace

Status Panel::from_planes(Side side, quant::Input input, Policy policy, Panel& output) {
  PanelInfo info;
  Status status = PanelInfo::describe(side, input.shape, policy, info);
  if (status != Status::ok) {
    return status;
  }
  Panel panel;
  status = PanelMap::compute(info, panel.map_);
  if (status != Status::ok) {
    return status;
  }
  quant::Capacity capacity;
  status = input.check_storage(capacity);
  if (status != Status::ok) {
    return status;
  }
  panel.values_.resize(panel.map_.value_bytes() / 4);
  panel.scales_.resize(panel.map_.scale_bytes() / 4);
  panel.selectors_.resize(panel.map_.selector_bytes() / 4);
  detail::Writer writer{panel.map_, {panel.values_.data(), panel.values_.size()},
                        {panel.scales_.data(), panel.scales_.size()},
                        {panel.selectors_.data(), panel.selectors_.size()}, panel.pruning_};
  status = writer.write(input);
  if (status == Status::ok) {
    output = std::move(panel);
  }
  return status;
}

Status Panel::from_float(Side side, kernels::Matrix<const float> input,
                         quant::Specification spec, Policy policy, Panel& output) {
  Status status = input.check();
  if (status != Status::ok) {
    return status;
  }
  auto order = side == Side::left ? kernels::Layout::row_major : kernels::Layout::column_major;
  quant::Shape shape{input.rows, input.cols, order, spec};
  PanelInfo info;
  status = PanelInfo::describe(side, shape, policy, info);
  if (status != Status::ok) {
    return status;
  }
  quant::Capacity sizes;
  status = quant::storage_for(shape, sizes);
  if (status != Status::ok) {
    return status;
  }
  std::vector<uint8_t> bytes(sizes.data_bytes);
  std::vector<uint8_t> scales(sizes.scale_bytes);
  quant::Output planes{shape, {bytes.data(), bytes.size()}, {scales.data(), scales.size()}};
  auto result = quant::quantize(input, planes);
  if (result.status != Status::ok) {
    return result.status;
  }
  return from_planes(side, planes.read_only(), policy, output);
}

bool Panel::consistent() const {
  return lines() != 0 && depth() != 0 && values_.size() == map_.value_bytes() / 4
      && scales_.size() == map_.scale_bytes() / 4 && selectors_.size() == map_.selector_bytes() / 4;
}

Status Panel::mask(size_t line, size_t group, uint8_t& selected) const {
  if (policy() == Policy::dense) {
    return Status::unsupported;
  }
  if (!consistent() || line >= lines() || group >= kernels::ceil_div(depth(), 4)) {
    return Status::invalid_argument;
  }
  selected = 0;
  for (size_t i = 0; i < 4; ++i) {
    size_t bit = map_.selector_bit(line, group * 4 + i);
    selected |= static_cast<uint8_t>(((selectors_[bit / 32] >> (bit % 32)) & 1u) << i);
  }
  return Status::ok;
}

Status Panel::get(size_t line, size_t k, float& value) const {
  if (!consistent() || line >= lines() || k >= depth()) {
    return Status::invalid_argument;
  }
  size_t bits = quant::encoding(spec().format).bits;
  size_t entry = k;
  if (policy() != Policy::dense) {
    uint8_t selected;
    Status status = mask(line, k / 4, selected);
    if (status != Status::ok) {
      return status;
    }
    uint32_t bit = 1u << (k % 4);
    if ((selected & bit) == 0) {
      value = 0;
      return Status::ok;
    }
    entry = (k / 4) * 2 + ((selected & (bit - 1)) != 0);
  }
  size_t index = line * (map_.stride() * 8 / bits) + entry;
  uint32_t code = expand(spec().format, extract(values_, index, bits));
  float decoded;
  Status status = quant::decode(code, spec().format, decoded);
  if (status != Status::ok) {
    return status;
  }
  float scale = spec().tensor_scale;
  if (spec().scaling != Scaling::uniform) {
    uint8_t raw = static_cast<uint8_t>(extract(scales_, map_.scale_byte(line, k), 8));
    status = quant::detail::effective_scale(spec(), raw, scale);
    if (status != Status::ok) {
      return status;
    }
  }
  value = decoded * scale;
  return Status::ok;
}

Status Panel::describe(PanelInfo& info) const {
  if (!consistent()) {
    return Status::insufficient_storage;
  }
  info = map_.info;
  return Status::ok;
}

Status combine(const Panel& left, const Panel& right, Problem& problem, float& tensor_scale) {
  PanelInfo a;
  PanelInfo b;
  Status status = left.describe(a);
  if (status != Status::ok) {
    return status;
  }
  status = right.describe(b);
  if (status != Status::ok) {
    return status;
  }
  return combine(a, b, problem, tensor_scale);
}

Status combine(PanelInfo left, PanelInfo right, Problem& problem, float& tensor_scale) {
  Status status = left.check();
  if (status != Status::ok) {
    return status;
  }
  status = right.check();
  if (status != Status::ok) {
    return status;
  }
  if (left.side != Side::left || right.side != Side::right || left.depth != right.depth) {
    return Status::invalid_shape;
  }
  auto a = left.spec();
  auto b = right.spec();
  if (a.format != b.format || a.scaling != b.scaling) {
    return Status::unsupported;
  }
  float factor = a.tensor_scale * b.tensor_scale;
  if (!kernels::finite(factor) || factor <= 0) {
    return Status::overflow;
  }
  Problem proposed{left.lines, right.lines, left.depth, a.format, a.scaling, left.policy};
  status = proposed.check();
  if (status == Status::ok) {
    problem = proposed;
    tensor_scale = factor;
  }
  return status;
}

} // namespace aigpu::blas::wmma
