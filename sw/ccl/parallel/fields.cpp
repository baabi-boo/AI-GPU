// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::ccl::mlp {
namespace detail {
namespace {

/// Each shape is declared once in full coordinates. Source ownership
/// determines its gradient placement, except that replicas are summed.
class Geometry {
public:
  Geometry(const ffn::Model& global, Share share, bool owner)
      : global_(global)
      , share_(share)
      , owner_(owner) {
  }

  Field source(std::size_t index) const {
    const auto& c = global_.config;
    if (!global_.count(source_slot(index))) {
      return {};
    }
    switch (index) {
    case AIGPU_FFN_X:
      return field(Placement::replicated, c.rows, c.input);
    case AIGPU_FFN_GATE:
    case AIGPU_FFN_UP:
      return field(Placement::rows, c.hidden, c.input);
    case AIGPU_FFN_DOWN:
      return field(Placement::columns, c.output, c.hidden);
    case AIGPU_FFN_GATE_BIAS:
    case AIGPU_FFN_UP_BIAS:
      return field(Placement::rows, c.hidden, 1);
    case AIGPU_FFN_DOWN_BIAS:
      return field(Placement::owner, c.output, 1);
    case AIGPU_FFN_GAIN:
    case AIGPU_FFN_OFFSET:
      return field(Placement::replicated, c.input, 1);
    case AIGPU_FFN_RESIDUAL:
      return field(Placement::owner, c.rows, c.output);
    case AIGPU_FFN_CHANNEL:
      return field(Placement::replicated, c.output, 1);
    case upstream: {
      bool shared = (c.gradients & ~single_owner) != 0;
      return field(shared ? Placement::replicated : Placement::owner, c.rows, c.output);
    }
    case hidden_keep:
      return field(Placement::columns, c.rows, c.hidden, 1);
    case output_keep:
      return field(Placement::replicated, c.rows, c.output, 1);
    case enabled:
      return field(Placement::replicated, c.rows, 1, 1);
    default:
      throw Error(Code::internal_error, "unhandled FFN source geometry");
    }
  }

  Field destination(std::size_t index) const {
    if (index == result) {
      return field(Placement::replicated, global_.config.rows, global_.config.output);
    }
    return global_.wants(index) ? source(index) : Field{};
  }

private:
  ffn::Model global_;
  Share share_;
  bool owner_;

  Field field(Placement placement, std::size_t rows, std::size_t columns,
              std::size_t bytes = sizeof(float)) const {
    Field view{placement, rows, columns, 0, 0, rows, columns, bytes};
    switch (placement) {
    case Placement::replicated:
      break;
    case Placement::rows:
      view.row = share_.begin;
      view.local_rows = share_.width;
      break;
    case Placement::columns:
      view.column = share_.begin;
      view.local_columns = share_.width;
      break;
    case Placement::owner:
      if (!owner_) {
        view.local_rows = 0;
      }
      break;
    case Placement::absent:
      throw Error(Code::internal_error, "absent FFN tensor has a shape");
    }
    return view;
  }
};

void verify(const Field& field, const ffn::Model& global, const ffn::Plan& plan, std::size_t slot) {
  invariant(global.count(slot) == field.global_elements(), "bad full FFN field geometry");
  invariant(plan.section(slot).bytes == field.bytes(), "bad local FFN field geometry");
  if (field.elements()) {
    invariant(field.global_index(field.elements() - 1) < field.global_elements(),
              "FFN partition exceeds full plane");
  }
}

} // namespace

Partition describe(const ffn::Model& global, ffn::Plan plan, Share share, bool owner) {
  Geometry geometry(global, share, owner);
  Partition partition{plan, share, {}, {}};
  for (std::size_t i = 0; i < source_count; ++i) {
    auto& field = partition.sources[i];
    field = geometry.source(i);
    verify(field, global, plan, source_slot(i));
  }
  for (std::size_t i = 0; i < destination_count; ++i) {
    auto& field = partition.destinations[i];
    field = geometry.destination(i);
    verify(field, global, plan, destination_slot(i));
  }
  return partition;
}

} // namespace detail

std::size_t Field::global_elements() const {
  return detail::multiply(rows, columns);
}

std::size_t Field::elements() const {
  detail::require(row <= rows && local_rows <= rows - row
                  && column <= columns && local_columns <= columns - column,
                  Code::invalid_shape, "local FFN tensor is outside full shape");
  return detail::multiply(local_rows, local_columns);
}

std::size_t Field::bytes() const {
  const auto count = elements();
  detail::require(!count || element_bytes, Code::invalid_shape, "zero-width FFN field");
  return detail::addressable(detail::multiply(count, element_bytes));
}

std::size_t Field::global_index(std::size_t local_index) const {
  detail::require(local_index < elements(), Code::invalid_argument, "FFN field index out of range");
  const auto r = row + local_index / local_columns;
  const auto c = column + local_index % local_columns;
  global_elements();
  return detail::add(detail::multiply(r, columns), c);
}

} // namespace aigpu::ccl::mlp
