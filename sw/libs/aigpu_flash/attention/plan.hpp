// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "auxiliary.hpp"
#include "../../aigpu_blas/ports/layout.hpp"

namespace aigpu::flash::attention {

namespace ports = blas::ports;

enum Slot : size_t {
  query,
  key,
  value,
  bias,
  slopes,
  head_scales,
  upstream,
  g_logsumexp,
  g_entropy,
  output,
  logsumexp,
  entropy,
  d_query,
  d_key,
  d_value,
  d_bias,
  d_heads,
  d_shared,
  slot_count
};

using Tensors = ports::Layout<slot_count>;

static_assert(sizeof(aigpu_attn_shape) == 120 && sizeof(aigpu_attn_sizes) == 128);
static_assert(sizeof(aigpu_attn_arrays) == 24 * sizeof(void*));
static_assert(offsetof(aigpu_attn_arrays, output) == 15 * sizeof(void*));
static_assert(Broadcast::query == AIGPU_ATTN_AXIS_QUERY && Broadcast::head == AIGPU_ATTN_AXIS_HEAD);
static_assert(Broadcast::batch == AIGPU_ATTN_AXIS_BATCH);
static_assert(static_cast<uint32_t>(BlockScope::batch_head) == AIGPU_ATTN_BLOCK_BATCH_HEAD);
static_assert(static_cast<uint32_t>(Pairing::split_half) == AIGPU_ATTN_ROTARY_SPLIT_HALF);

class Plan {
public:
  static Status build(const aigpu_attn_shape& shape, Plan& result) {
    Plan plan;
    plan.shape_ = shape;
    Status status = plan.geometry();
    if (status == Status::ok) {
      status = plan.controls();
    }
    if (status == Status::ok) {
      status = Auxiliary::plan(plan.grid_, shape, plan.auxiliary_);
    }
    if (status == Status::ok) {
      status = plan.tensors();
    }
    if (status == Status::ok) {
      status = plan.workspace();
    }
    if (status == Status::ok) {
      result = plan;
    }
    return status;
  }

  Geometry grid() const {
    return grid_;
  }

  aigpu_attn_shape shape() const {
    return shape_;
  }

  const Auxiliary& auxiliary() const & {
    return auxiliary_;
  }

  const Auxiliary& auxiliary() const && = delete;

  const Tensors& layout() const & {
    return layout_;
  }

  const Tensors& layout() const && = delete;

  aigpu_attn_sizes sizes() const {
    return sizes_;
  }

  bool selected(uint32_t options) const {
    return (shape_.flags & options) != 0;
  }

  bool derivative(uint32_t leaves) const {
    return (shape_.gradients & leaves) != 0;
  }

  bool backward() const {
    return shape_.gradients != 0;
  }

  bool parameters() const {
    return derivative(AIGPU_ATTN_D_HEADS | AIGPU_ATTN_D_SHARED);
  }

  /// Apply the same geometry and mask projections to the host and
  /// device addresses. Validate all metadata extents in the descriptor.
  Status rules(const Side& side, const Tensor& offsets, Buffer multipliers,
               Buffer relative, Rules& result) const {
    if (!layout_.ready()) {
      return Status::wrong_order;
    }
    // Rules accepts a subset of these descriptors as optional in
    // isolation. Here the plan has committed to their exact presence.
    if (selected(AIGPU_ATTN_SEQUENCES) != !side.sequences.absent()
        || selected(AIGPU_ATTN_MASK) != !side.mask.absent()
        || selected(AIGPU_ATTN_KEEP) != !side.keep.absent()
        || selected(AIGPU_ATTN_SLOPES) != !relative.absent()
        || selected(AIGPU_ATTN_HEAD_SCALES) != !multipliers.absent()
        || selected(AIGPU_ATTN_BIAS) != !offsets.absent()) {
      return Status::invalid_argument;
    }
    Rules rules;
    rules.batch.grid = grid_;
    rules.batch.limits = side.sequences;
    rules.mask.window = {shape_.left, shape_.right, shape_.sinks};
    rules.mask.blocks = {side.offsets, side.columns, shape_.query_block, shape_.key_block,
                         shape_.block_entries, static_cast<BlockScope>(shape_.block_scope)};
    rules.mask.columns.bitmap = side.mask;
    rules.mask.columns.pitch = auxiliary_.visibility().pitch();
    rules.dropout.keep.bitmap = side.keep;
    rules.dropout.keep.pitch = auxiliary_.keep().pitch();
    rules.dropout.multiplier = selected(AIGPU_ATTN_KEEP) ? shape_.multiplier : 1;
    rules.rotary = {side.rotary, shape_.first_position, shape_.positions, shape_.first_feature,
                    shape_.rotary_features, static_cast<Pairing>(shape_.pairing)};
    rules.scoring.scale = shape_.scale;
    rules.scoring.cap = shape_.cap;
    rules.scoring.slopes = relative;
    rules.scoring.head_scales = multipliers;
    rules.scoring.bias = offsets;
    if (selected(AIGPU_ATTN_BIAS)) {
      Status status = bias_scope({shape_.bias_axes}, rules.scoring.scope);
      if (status != Status::ok) {
        return status;
      }
    }
    Status status = rules.check();
    if (status == Status::ok) {
      result = rules;
    }
    return status;
  }

private:
  aigpu_attn_shape shape_{};
  Geometry grid_;
  Auxiliary auxiliary_;
  Tensors layout_;
  aigpu_attn_sizes sizes_{};

  Status geometry() {
    if (shape_.order > AIGPU_ATTN_TOKEN_MAJOR) {
      return Status::invalid_layout;
    }
    Order order = shape_.order == AIGPU_ATTN_TOKEN_MAJOR ? Order::token_major : Order::head_major;
    grid_ = {shape_.batches, shape_.queries, shape_.keys, shape_.heads, shape_.kv_heads,
             shape_.width, shape_.values, order};
    Status status = grid_.check();
    if (status != Status::ok) {
      return status;
    }
    if (shape_.partitions > grid_.keys || shape_.sinks > grid_.keys) {
      return Status::invalid_shape;
    }
    return Status::ok;
  }

  bool axes_ok(uint32_t flag, uint32_t axes) const {
    return selected(flag) ? Broadcast{axes}.valid() : !axes;
  }

  Status controls() const {
    if (shape_.reserved || shape_.flags >= (AIGPU_ATTN_G_ENTROPY << 1)
        || shape_.gradients >= (AIGPU_ATTN_D_SHARED << 1)) {
      return Status::unsupported;
    }
    if (!kernels::finite(shape_.scale) || !kernels::finite(shape_.cap)
        || !kernels::finite(shape_.multiplier)) {
      return Status::nonfinite;
    }
    if (shape_.scale <= 0 || shape_.cap < 0
        || (selected(AIGPU_ATTN_KEEP) ? shape_.multiplier < 1 : shape_.multiplier != 0)) {
      return Status::invalid_argument;
    }
    if (!axes_ok(AIGPU_ATTN_BIAS, shape_.bias_axes) || !axes_ok(AIGPU_ATTN_MASK, shape_.mask_axes)
        || !axes_ok(AIGPU_ATTN_KEEP, shape_.keep_axes)) {
      return Status::invalid_argument;
    }
    if ((derivative(AIGPU_ATTN_D_BIAS) && !selected(AIGPU_ATTN_BIAS))
        || (derivative(AIGPU_ATTN_D_HEADS) && !selected(AIGPU_ATTN_SLOPES | AIGPU_ATTN_HEAD_SCALES))
        || (selected(AIGPU_ATTN_G_ENTROPY) && (!backward() || !selected(AIGPU_ATTN_ENTROPY)))
        || (selected(AIGPU_ATTN_G_LOGSUMEXP) && (!backward() || !selected(AIGPU_ATTN_LOGSUMEXP)))) {
      return Status::invalid_argument;
    }
    return Status::ok;
  }

  Status tensors() {
    using ports::Role;
    size_t qr = grid_.query_rows();
    size_t kr = grid_.kv_rows();
    size_t br = Broadcast{shape_.bias_axes}.rows(grid_);
    auto width = grid_.width;
    auto values = grid_.values;
    Status status = Status::ok;
    auto add = [&](Slot slot, Role role, size_t rows, size_t cols, bool enabled = true) {
      if (enabled && status == Status::ok) {
        status = layout_.add(slot, role, rows, cols);
      }
    };
    add(query, Role::input, qr, width);
    add(key, Role::input, kr, width);
    add(value, Role::input, kr, values);
    add(bias, Role::input, br, grid_.keys, selected(AIGPU_ATTN_BIAS));
    add(slopes, Role::input, 1, grid_.heads, selected(AIGPU_ATTN_SLOPES));
    add(head_scales, Role::input, 1, grid_.heads, selected(AIGPU_ATTN_HEAD_SCALES));
    add(upstream, Role::input, qr, values, backward());
    add(g_logsumexp, Role::input, qr, 1, selected(AIGPU_ATTN_G_LOGSUMEXP));
    add(g_entropy, Role::input, qr, 1, selected(AIGPU_ATTN_G_ENTROPY));
    add(output, Role::output, qr, values);
    add(logsumexp, Role::output, qr, 1, selected(AIGPU_ATTN_LOGSUMEXP));
    add(entropy, Role::output, qr, 1, selected(AIGPU_ATTN_ENTROPY));
    add(d_query, Role::output, qr, width, derivative(AIGPU_ATTN_D_QUERY));
    add(d_key, Role::output, kr, width, derivative(AIGPU_ATTN_D_KEY));
    add(d_value, Role::output, kr, values, derivative(AIGPU_ATTN_D_VALUE));
    add(d_bias, Role::output, br, grid_.keys, derivative(AIGPU_ATTN_D_BIAS));
    add(d_heads, Role::output, grid_.heads, 2, derivative(AIGPU_ATTN_D_HEADS));
    add(d_shared, Role::output, 1, 2, derivative(AIGPU_ATTN_D_SHARED));
    return status == Status::ok ? layout_.seal() : status;
  }

  Status workspace() {
    TrainingStorage::Size tape{};
    Partitions::Size split{};
    if (backward()) {
      Status status = TrainingStorage::capacity(grid_, parameters(), tape);
      if (status != Status::ok) {
        return status;
      }
    } else if (selected(AIGPU_ATTN_LOGSUMEXP | AIGPU_ATTN_ENTROPY)) {
      if (!kernels::checked_mul(grid_.query_rows(), sizeof(Record), tape.total)) {
        return Status::overflow;
      }
    }
    if (shape_.partitions) {
      Status status = Partitions::capacity(grid_, shape_.partitions, split);
      if (status != Status::ok) {
        return status;
      }
    }
    size_t total;
    if (!kernels::checked_add(layout_.bytes(), auxiliary_.bytes(), total)
        || !kernels::checked_add(total, tape.total, total)
        || !kernels::checked_add(total, split.total, total) || total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    sizes_ = {grid_.query_rows(), grid_.kv_rows(), layout_.elements(query), layout_.elements(key),
              layout_.elements(value), layout_.elements(output), layout_.elements(bias),
              auxiliary_.entries(Field::mask), auxiliary_.entries(Field::keep),
              auxiliary_.entries(Field::rotary), auxiliary_.entries(Field::offsets),
              layout_.bytes(), auxiliary_.bytes(), tape.total, split.total, total};
    return Status::ok;
  }
};

} // namespace aigpu::flash::attention
