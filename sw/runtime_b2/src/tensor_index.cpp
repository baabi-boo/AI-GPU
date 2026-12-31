// SPDX-License-Identifier: Apache-2.0
#include "tensor_internal.hpp"

#include <cstring>
#include <numeric>
#include <sstream>

namespace aigpu::b2 {

namespace {

using detail::Access;
using detail::AliasPolicy;
using detail::CopyLayout;
using detail::output_use;
using detail::require;

class Indices {
public:
  Indices(const AxisIndex& indices, std::size_t count, std::size_t width)
      : count_(count)
      , width_(width)
      , bytes_(indices.width == IndexWidth::i32 ? 4 : 8)
      , negative_(indices.allow_negative) {
    require(indices.width == IndexWidth::i32 || indices.width == IndexWidth::i64,
            Code::invalid_argument, "unknown tensor index format");
    require(indices.storage.size() == detail::checked_multiply(count, bytes_),
            Code::invalid_argument, "index vector length");
  }

  std::size_t count() const noexcept {
    return count_;
  }

  std::size_t read(const std::uint8_t* data, std::size_t position) const {
    auto* word = data + position * bytes_;
    std::uint64_t bits = 0;
    for (std::size_t i = 0; i < bytes_; ++i) {
      bits |= static_cast<std::uint64_t>(word[i]) << (8 * i);
    }
    if ((word[bytes_ - 1] & 0x80) == 0) {
      if (bits < width_) {
        return static_cast<std::size_t>(bits);
      }
    } else if (negative_) {
      // Compute the magnitude in the unsigned domain, including the minimum signed code.
      const auto mask = bytes_ == 4 ? UINT64_C(0xffffffff) : UINT64_MAX;
      const auto distance = (~bits & mask) + 1;
      if (distance <= width_) {
        return width_ - static_cast<std::size_t>(distance);
      }
    }
    std::ostringstream message;
    message << "index at position " << position << " exceeds axis length " << width_;
    throw Error(Code::out_of_range, message.str());
  }

private:
  std::size_t count_;
  std::size_t width_;
  std::size_t bytes_;
  bool negative_;
};

struct Assignment {
  std::size_t output;
  std::size_t input;
};

void scatter_indexed(Arguments& args, const CopyLayout& layout,
                     const Indices& plan, DuplicatePolicy duplicates) {
  const auto* indices = args.read(2);
  std::vector<Assignment> assignments;
  assignments.reserve(plan.count());
  for (std::size_t i = 0; i < plan.count(); ++i) {
    assignments.push_back({plan.read(indices, i), i});
  }
  // Memory usage follows the index vector even for sparse updates of a large destination.
  std::sort(assignments.begin(), assignments.end(), [](const Assignment& a, const Assignment& b) {
    return a.output < b.output || (a.output == b.output && a.input < b.input);
  });
  auto* output = args.write(0);
  const auto* input = args.read(1);
  std::size_t i = 0;
  while (i < assignments.size()) {
    auto end = i + 1;
    while (end < assignments.size() && assignments[end].output == assignments[i].output) {
      ++end;
    }
    if (end > i + 1 && duplicates == DuplicatePolicy::reject) {
      std::ostringstream message;
      message << "duplicate scatter destination " << assignments[i].output
              << " at positions " << assignments[i].input << " and " << assignments[i + 1].input;
      throw Error(Code::invalid_argument, message.str());
    }
    const auto& choose = assignments[duplicates == DuplicatePolicy::keep_last ? end - 1 : i];
    layout.run(output, input, choose.output, choose.input);
    i = end;
  }
}

std::size_t remap(std::size_t index, std::size_t before, std::size_t size, Padding mode) {
  const bool left = index < before;
  const auto distance = left ? before - index : index - before;
  if (!left && distance < size) {
    return distance;
  }
  switch (mode) {
  case Padding::constant:
    return size;
  case Padding::edge:
    return left ? 0 : size - 1;
  case Padding::circular:
    return left ? size - 1 - (distance - 1) % size : distance % size;
  case Padding::reflect: {
    if (size == 1) {
      return 0;
    }
    const auto length = size - 1;
    const auto offset = distance % length;
    return (distance / length) % 2 ? length - offset : offset;
  }
  case Padding::symmetric: {
    const auto position = left ? distance - 1 : distance;
    const auto offset = position % size;
    return (position / size) % 2 ? size - 1 - offset : offset;
  }
  }
  detail::fail(Code::invalid_argument, "unknown padding mode");
}

class PadLayout {
public:
  PadLayout(const TensorView& destination, const TensorView& source,
            TensorShape before, Padding mode, std::vector<std::uint8_t> element)
      : output_(destination)
      , input_(source)
      , before_(std::move(before))
      , mode_(mode)
      , element_(std::move(element)) {
    detail::check_readable(source);
    require(destination.rank() == source.rank() && before_.size() == source.rank(),
            Code::invalid_argument, "padding rank mismatch");
    require(destination.element_bytes() == source.element_bytes(),
            Code::invalid_argument, "padding element size mismatch");
    require(mode == Padding::constant || mode == Padding::edge || mode == Padding::reflect
            || mode == Padding::symmetric || mode == Padding::circular,
            Code::invalid_argument, "unknown padding mode");
    for (std::size_t i = 0; i < source.rank(); ++i) {
      const auto count = destination.extent(i);
      require(before_[i] <= count && source.extent(i) <= count - before_[i],
              Code::invalid_argument, "padding exceeds output extent");
    }
    if (mode == Padding::constant) {
      if (element_.empty()) {
        element_.resize(source.element_bytes());
      }
      require(element_.size() == source.element_bytes(), Code::invalid_argument, "padding element size");
    } else {
      require(element_.empty(), Code::invalid_argument, "unused padding element");
    }
  }

  void run(Arguments& args) const {
    auto* output = args.write(0);
    const auto* input = args.read(1);
    for (std::size_t i = 0; i < output_.elements(); ++i) {
      const auto* bytes = select(input, i);
      std::memcpy(output + output_.offset(i), bytes, output_.element_bytes());
    }
  }

private:
  const std::uint8_t* select(const std::uint8_t* input, std::size_t ordinal) const {
    std::size_t offset = input_.origin();
    for (std::size_t i = input_.rank(); i > 0;) {
      --i;
      const auto width = output_.extent(i);
      const auto index = remap(ordinal % width, before_[i], input_.extent(i), mode_);
      if (index == input_.extent(i)) {
        return element_.data();
      }
      offset = detail::advance(offset, input_.stride(i), index);
      ordinal /= width;
    }
    return input + offset;
  }

  TensorView output_;
  TensorView input_;
  TensorShape before_;
  Padding mode_;
  std::vector<std::uint8_t> element_;
};

} // namespace

Command gather(const TensorView& destination, const TensorView& source,
               std::size_t axis, AxisIndex indices) {
  Indices plan(indices, destination.extent(axis), source.extent(axis));
  CopyLayout layout(destination, source, axis);
  return Access::command(Kind::tensor_gather, "gather",
                         {output_use(destination), {source.storage(), Mode::read},
                          {indices.storage, Mode::read}},
                         [layout = std::move(layout), plan](Arguments& args) {
    auto* output = args.write(0);
    const auto* input = args.read(1);
    const auto* indices = args.read(2);
    for (std::size_t i = 0; i < plan.count(); ++i) {
      layout.run(output, input, i, plan.read(indices, i));
    }
  }, AliasPolicy::snapshot_inputs);
}

Command scatter(const TensorView& destination, const TensorView& source,
                std::size_t axis, AxisIndex indices, DuplicatePolicy duplicates) {
  require(duplicates == DuplicatePolicy::reject || duplicates == DuplicatePolicy::keep_first
          || duplicates == DuplicatePolicy::keep_last,
          Code::invalid_argument, "unknown duplicate policy");
  Indices plan(indices, source.extent(axis), destination.extent(axis));
  CopyLayout layout(destination, source, axis);
  return Access::command(Kind::tensor_scatter, "scatter",
                         {output_use(destination, true), {source.storage(), Mode::read},
                          {indices.storage, Mode::read}},
                         [layout = std::move(layout), plan, duplicates](Arguments& args) {
    scatter_indexed(args, layout, plan, duplicates);
  }, AliasPolicy::snapshot_inputs);
}

Command pad_tensor(const TensorView& destination, const TensorView& source,
                   TensorShape before, Padding mode, std::vector<std::uint8_t> element) {
  PadLayout layout(destination, source, std::move(before), mode, std::move(element));
  return Access::command(Kind::tensor_pad, "tensor pad",
                         {output_use(destination), {source.storage(), Mode::read}},
                         [layout = std::move(layout)](Arguments& args) {
    layout.run(args);
  }, AliasPolicy::snapshot_inputs);
}

} // namespace aigpu::b2
