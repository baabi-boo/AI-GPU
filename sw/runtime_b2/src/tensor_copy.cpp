// SPDX-License-Identifier: Apache-2.0
#include "tensor_internal.hpp"

#include <cstring>

namespace aigpu::b2::detail {

CopyLayout::CopyLayout(const TensorView& destination, const TensorView& source,
                       std::size_t indexed_axis)
    : output_(destination.origin())
    , input_(source.origin())
    , bytes_per_block_(destination.element_bytes()) {
  output_use(destination);
  check_readable(source);
  require(destination.element_bytes() == source.element_bytes(),
          Code::invalid_argument, "copy changes element size");
  require(destination.rank() == source.rank(), Code::invalid_argument, "copy rank mismatch");
  std::vector<CopyAxis> loops;
  for (std::size_t i = 0; i < destination.rank(); ++i) {
    if (i == indexed_axis) {
      output_step_ = destination.stride(i);
      input_step_ = source.stride(i);
      continue;
    }
    require(destination.extent(i) == source.extent(i),
            Code::invalid_argument, "copy shape mismatch");
    if (destination.extent(i) != 1) {
      loops.push_back({destination.extent(i), destination.stride(i), source.stride(i)});
    }
  }
  std::sort(loops.begin(), loops.end(), [](const CopyAxis& a, const CopyAxis& b) {
    return magnitude(a.output) < magnitude(b.output);
  });
  for (const auto& loop : loops) {
    if (axes_.empty() && magnitude(loop.output) == bytes_per_block_
        && loop.output == loop.input) {
      if (loop.output < 0) {
        output_ = advance(output_, loop.output, loop.extent - 1);
        input_ = advance(input_, loop.input, loop.extent - 1);
      }
      bytes_per_block_ *= loop.extent;
    } else {
      blocks_ *= loop.extent;
      axes_.push_back(loop);
    }
  }
}

void CopyLayout::run(std::uint8_t* destination, const std::uint8_t* source,
                     std::size_t output_index, std::size_t input_index) const noexcept {
  auto output = advance(output_, output_step_, output_index);
  auto input = advance(input_, input_step_, input_index);
  std::array<std::size_t, TensorView::max_rank> index{};
  for (std::size_t block = 0; block < blocks_; ++block) {
    std::memcpy(destination + output, source + input, bytes_per_block_);
    if (block + 1 == blocks_) {
      break;
    }
    for (std::size_t i = 0; i < axes_.size(); ++i) {
      const auto& axis = axes_[i];
      if (++index[i] < axis.extent) {
        output = advance(output, axis.output, 1);
        input = advance(input, axis.input, 1);
        break;
      }
      index[i] = 0;
      output = advance(output, -axis.output, axis.extent - 1);
      input = advance(input, -axis.input, axis.extent - 1);
    }
  }
}

std::size_t CopyLayout::blocks() const noexcept {
  return blocks_;
}

std::size_t CopyLayout::bytes_per_block() const noexcept {
  return bytes_per_block_;
}

} // namespace aigpu::b2::detail

namespace aigpu::b2 {

namespace {

using detail::Access;
using detail::AliasPolicy;
using detail::CopyLayout;
using detail::output_use;
using detail::require;

struct Part {
  CopyLayout copy;
  std::size_t offset;
};

std::vector<Part> partition(const TensorView& whole, std::size_t axis,
                            const std::vector<TensorView>& parts, bool split) {
  require(!parts.empty() && parts.size() <= 1023,
          Code::invalid_argument, "expected 1 to 1023 tensor parts");
  const auto size = whole.extent(axis);
  std::size_t cursor = 0;
  std::vector<Part> plan;
  plan.reserve(parts.size());
  for (const auto& part : parts) {
    const auto count = part.extent(axis);
    require(count <= size - cursor, Code::invalid_argument, "tensor parts exceed whole");
    const auto window = whole.slice(axis, cursor, count);
    const auto offset = window.storage().offset() - whole.storage().offset();
    if (split) {
      plan.push_back({CopyLayout(part, window), offset});
    } else {
      plan.push_back({CopyLayout(window, part), offset});
    }
    cursor += count;
  }
  require(cursor == size, Code::invalid_argument, "incomplete tensor partition");
  return plan;
}

void repeat_pattern(std::uint8_t* out, std::size_t total,
                    const std::vector<std::uint8_t>& element) {
  if (element.size() == 1) {
    std::memset(out, element[0], total);
    return;
  }
  std::size_t written = element.size();
  std::memcpy(out, element.data(), written);
  while (written < total) {
    const auto amount = std::min(written, total - written);
    std::memcpy(out + written, out, amount);
    written += amount;
  }
}

} // namespace

TensorCopyInfo describe_copy(const TensorView& destination, const TensorView& source) {
  CopyLayout layout(destination, source);
  const auto staging = detail::checked_add(destination.storage().size(), source.storage().size());
  return {destination.packed_bytes(), staging, layout.blocks(), layout.bytes_per_block(),
          destination.storage().overlaps(source.storage()), !destination.dense()};
}

Command copy_tensor(const TensorView& destination, const TensorView& source) {
  CopyLayout layout(destination, source);
  return Access::command(Kind::tensor_copy, "tensor copy",
                         {output_use(destination), {source.storage(), Mode::read}},
                         [layout = std::move(layout)](Arguments& args) {
    layout.run(args.write(0), args.read(1));
  }, AliasPolicy::snapshot_inputs);
}

Command pack_tensor(Buffer destination, const TensorView& source) {
  require(destination.size() == source.packed_bytes(), Code::invalid_argument, "pack byte count");
  return copy_tensor(TensorView::contiguous(destination, source.element_bytes(), source.shape()), source);
}

Command unpack_tensor(const TensorView& destination, Buffer source) {
  require(source.size() == destination.packed_bytes(), Code::invalid_argument, "unpack byte count");
  auto input = TensorView::contiguous(source, destination.element_bytes(), destination.shape());
  return copy_tensor(destination, input);
}

Command fill_tensor(const TensorView& destination, std::vector<std::uint8_t> element) {
  require(element.size() == destination.element_bytes(), Code::invalid_argument, "fill element size");
  return Access::command(Kind::tensor_fill, "tensor fill", {output_use(destination)},
                         [destination, pattern = std::move(element)](Arguments& args) {
    auto* output = args.write(0);
    if (destination.dense()) {
      repeat_pattern(output, args.size(0), pattern);
    } else {
      for (std::size_t i = 0; i < destination.elements(); ++i) {
        std::memcpy(output + destination.offset(i), pattern.data(), pattern.size());
      }
    }
  });
}

Command concatenate(const TensorView& destination, std::size_t axis,
                    const std::vector<TensorView>& sources) {
  auto plan = partition(destination, axis, sources, false);
  std::vector<Use> uses{output_use(destination)};
  for (const auto& source : sources) {
    uses.push_back({source.storage(), Mode::read});
  }
  return Access::command(Kind::tensor_join, "concatenate", std::move(uses),
                         [plan = std::move(plan)](Arguments& args) {
    auto* output = args.write(0);
    for (std::size_t i = 0; i < plan.size(); ++i) {
      plan[i].copy.run(output + plan[i].offset, args.read(i + 1));
    }
  }, AliasPolicy::snapshot_inputs);
}

Command split(const std::vector<TensorView>& destinations, std::size_t axis,
              const TensorView& source) {
  auto plan = partition(source, axis, destinations, true);
  std::vector<Use> uses{{source.storage(), Mode::read}};
  for (const auto& destination : destinations) {
    uses.push_back(output_use(destination));
  }
  return Access::command(Kind::tensor_split, "split", std::move(uses),
                         [plan = std::move(plan)](Arguments& args) {
    const auto* input = args.read(0);
    for (std::size_t i = 0; i < plan.size(); ++i) {
      plan[i].copy.run(args.write(i + 1), input + plan[i].offset);
    }
  }, AliasPolicy::snapshot_inputs);
}

} // namespace aigpu::b2
