// SPDX-License-Identifier: Apache-2.0
#include <aigpu/collective.hpp>
#include "../src/internal.hpp"

#include <cstring>

namespace aigpu::b2 {
namespace {

using detail::require;
using ccl::Rank;

std::uint64_t load_field(const std::uint8_t* data) {
  std::uint64_t value = 0;
  for (unsigned i = 0; i < 8; ++i) {
    value |= std::uint64_t(data[i]) << (i * 8);
  }
  return value;
}

void write_field(std::uint8_t* data, std::uint64_t value) {
  for (unsigned i = 0; i < 8; ++i) {
    data[i] = static_cast<std::uint8_t>(value >> (i * 8));
  }
}

void report(std::uint8_t* data, const ccl::Statistics& statistics) {
  write_field(data, statistics.transfers);
  write_field(data + 8, statistics.payload_bytes);
  write_field(data + 16, statistics.combined_elements);
  write_field(data + 24, statistics.saturated_elements);
}

Code translate(ccl::Code code) {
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

Pair bind_rank(const RankBuffers& buffers, const ccl::Extent& extent, std::vector<Use>& uses) {
  return {Operand(buffers.input, extent.input_bytes, true, uses),
          Operand(buffers.output, extent.output_bytes, false, uses)};
}

Pair bind_rank(const ccl::Plan& plan, Rank rank, const RankBuffers& buffers,
               std::vector<Use>& uses) {
  return bind_rank(buffers, plan.layout().at(rank), uses);
}

Pair bind_rank(const ccl::TensorPlan& plan, Rank rank, const RankBuffers& buffers,
               std::vector<Use>& uses) {
  return bind_rank(buffers, plan.layout().at(rank), uses);
}

Pair bind_rank(const ccl::TensorPlan& plan, Rank rank, const RankTensors& tensors,
               std::vector<Use>& uses) {
  const auto width = element_bytes(plan.request().type);
  return {Operand(tensors.input, plan.input(rank), width, true, uses),
          Operand(tensors.output, plan.output(rank), width, false, uses)};
}

template <typename Schedule>
void execute_host(Arguments& args, const Schedule& plan, const std::vector<Pair>& pairs,
                  bool collect_stats) {
  std::vector<ccl::Bytes> inputs(pairs.size());
  std::vector<ccl::Bytes> outputs(pairs.size());
  std::vector<ccl::Binding> bindings;
  bindings.reserve(pairs.size());
  for (Rank rank = 0; rank < pairs.size(); ++rank) {
    const auto& pair = pairs[rank];
    bindings.push_back({pair.input.input(args, inputs[rank]), pair.output.output(args, outputs[rank])});
  }
  auto stats = ccl::execute(plan, bindings);
  for (Rank rank = 0; rank < pairs.size(); ++rank) {
    pairs[rank].output.commit(args, outputs[rank]);
  }
  if (collect_stats) {
    report(args.write(args.count() - 1), stats);
  }
}

template <typename Schedule, typename ArgumentsByRank>
Command bind_command(Schedule plan, const ArgumentsByRank& tensors, Buffer record) {
  const auto& layout = plan.layout();
  require(layout.ranks() == tensors.size(), Code::invalid_argument,
          "collective requires one binding per rank");
  std::vector<Pair> pairs;
  std::vector<Use> uses;
  pairs.reserve(layout.ranks());
  for (Rank rank = 0; rank < layout.ranks(); ++rank) {
    pairs.push_back(bind_rank(plan, rank, tensors[rank], uses));
  }
  const bool collect_stats = record.size() != 0;
  if (collect_stats) {
    require(record.size() == CollectiveStats::bytes, Code::invalid_argument,
            "collective statistics buffer must hold exactly one record");
    uses.push_back({std::move(record), Mode::write});
  }
  std::string label = std::string("aigpuCCL host ") + name(layout.request().operation);
  auto work = [plan = std::move(plan), pairs = std::move(pairs), collect_stats](Arguments& args) {
    try {
      execute_host(args, plan, pairs, collect_stats);
    } catch (const ccl::Error& error) {
      throw Error(translate(error.code()), error.what());
    }
  };
  return detail::Access::command(Kind::host, std::move(label), std::move(uses),
                                 std::move(work), detail::AliasPolicy::snapshot_inputs);
}

} // namespace

CollectiveStats CollectiveStats::read(const std::vector<std::uint8_t>& record) {
  require(record.size() == bytes, Code::invalid_argument, "incorrect collective stats length");
  const auto* data = record.data();
  return {load_field(data), load_field(data + 8), load_field(data + 16), load_field(data + 24)};
}

Command collective(ccl::Plan plan, std::vector<RankBuffers> buffers, Buffer statistics) {
  return bind_command(std::move(plan), buffers, std::move(statistics));
}

Command collective(ccl::TensorPlan plan, std::vector<RankBuffers> buffers, Buffer statistics) {
  return bind_command(std::move(plan), buffers, std::move(statistics));
}

Command collective_views(ccl::TensorPlan plan, std::vector<RankTensors> tensors, Buffer statistics) {
  return bind_command(std::move(plan), tensors, std::move(statistics));
}

} // namespace aigpu::b2
