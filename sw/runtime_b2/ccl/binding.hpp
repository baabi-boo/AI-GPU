// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/collective.hpp>
#include "../src/internal.hpp"

#include <cstring>

namespace aigpu::b2::collective_detail {

using detail::require;
using ccl::Rank;

inline std::uint64_t load_field(const std::uint8_t* data) {
  std::uint64_t value = 0;
  for (unsigned i = 0; i < 8; ++i) {
    value |= std::uint64_t(data[i]) << (i * 8);
  }
  return value;
}

inline void write_field(std::uint8_t* data, std::uint64_t value) {
  for (unsigned i = 0; i < 8; ++i) {
    data[i] = static_cast<std::uint8_t>(value >> (i * 8));
  }
}

inline void report(std::uint8_t* data, const ccl::Statistics& statistics) {
  write_field(data, statistics.transfers);
  write_field(data + 8, statistics.payload_bytes);
  write_field(data + 16, statistics.combined_elements);
  write_field(data + 24, statistics.saturated_elements);
}

inline Code translate(ccl::Code code) {
  switch (code) {
  case ccl::Code::invalid_argument:
  case ccl::Code::invalid_shape:
  case ccl::Code::invalid_rank:
  case ccl::Code::invalid_order:
    return Code::invalid_argument;
  case ccl::Code::overflow:
    return Code::out_of_range;
  case ccl::Code::unsupported:
    return Code::not_supported;
  case ccl::Code::resource_limit:
    return Code::out_of_memory;
  case ccl::Code::non_finite:
  case ccl::Code::corrupt_message:
    return Code::malformed_data;
  case ccl::Code::disconnected:
  case ccl::Code::transport_error:
  case ccl::Code::timeout:
  case ccl::Code::aborted:
    return Code::backend_error;
  case ccl::Code::internal_error:
    return Code::internal_error;
  }
  return Code::internal_error;
}

class Operand final {
public:
  Operand(const Buffer& buffer, std::size_t bytes, bool reading, std::vector<Use>& uses) {
    require(buffer.size() == bytes, Code::invalid_argument, "collective byte count mismatch");
    if (bytes) {
      index_ = uses.size();
      uses.push_back({buffer, reading ? Mode::read : Mode::write});
    }
  }

  Operand(const std::optional<TensorView>& view, const ccl::TensorLayout& side,
          std::size_t element, bool reading, std::vector<Use>& uses) {
    require(view.has_value() == (side.bytes() != 0), Code::invalid_argument,
            "missing or unexpected collective tensor");
    if (!view) {
      return;
    }
    require(view->shape() == side.shape() && view->element_bytes() == element,
            Code::invalid_argument, "collective tensor dimensions or element width mismatch");
    require(reading || view->writable(), Code::access_denied, "read-only collective output");
    index_ = uses.size();
    const auto storage = view->storage();
    const bool preserves_padding = !reading && storage.size() > view->packed_bytes();
    const auto output = preserves_padding ? Mode::read_write : Mode::write;
    uses.push_back({storage, reading ? Mode::read : output});
    if (!view->contiguous()) {
      view_ = view;
    }
  }

  ccl::Input input(Arguments& args, ccl::Bytes& packed) const {
    if (index_ == SIZE_MAX) {
      return {};
    }
    const auto* data = args.read(index_);
    if (!view_) {
      return {data, args.size(index_)};
    }
    packed.resize(view_->packed_bytes());
    const auto width = view_->element_bytes();
    for (std::size_t i = 0; i < view_->elements(); ++i) {
      std::memcpy(packed.data() + i * width, data + view_->offset(i), width);
    }
    return {packed.data(), packed.size()};
  }

  ccl::Output output(Arguments& args, ccl::Bytes& packed) const {
    if (index_ == SIZE_MAX) {
      return {};
    }
    if (!view_) {
      return {args.write(index_), args.size(index_)};
    }
    packed.resize(view_->packed_bytes());
    return {packed.data(), packed.size()};
  }

  void commit(Arguments& args, const ccl::Bytes& packed) const {
    if (!view_) {
      return;
    }
    auto* data = args.write(index_);
    const auto width = view_->element_bytes();
    for (std::size_t i = 0; i < view_->elements(); ++i) {
      std::memcpy(data + view_->offset(i), packed.data() + i * width, width);
    }
  }

private:
  std::size_t index_ = SIZE_MAX;
  std::optional<TensorView> view_;
};

struct Pair {
  Operand input;
  Operand output;
};

inline Pair bind_rank(const RankBuffers& buffers, const ccl::Extent& extent, std::vector<Use>& uses) {
  return {Operand(buffers.input, extent.input_bytes, true, uses),
          Operand(buffers.output, extent.output_bytes, false, uses)};
}

inline Pair bind_rank(const ccl::Plan& plan, Rank rank, const RankBuffers& buffers,
                      std::vector<Use>& uses) {
  return bind_rank(buffers, plan.layout().at(rank), uses);
}

inline Pair bind_rank(const ccl::TensorPlan& plan, Rank rank, const RankBuffers& buffers,
                      std::vector<Use>& uses) {
  return bind_rank(buffers, plan.layout().at(rank), uses);
}

inline Pair bind_rank(const ccl::TensorPlan& plan, Rank rank, const RankTensors& tensors,
                      std::vector<Use>& uses) {
  const auto width = element_bytes(plan.request().type);
  return {Operand(tensors.input, plan.input(rank), width, true, uses),
          Operand(tensors.output, plan.output(rank), width, false, uses)};
}

} // namespace aigpu::b2::collective_detail
