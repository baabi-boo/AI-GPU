// SPDX-License-Identifier: Apache-2.0
#include "common.hpp"

namespace aigpu::ccl {

Layout Layout::make(Request request, Rank ranks) {
  request.validate(ranks);
  Layout layout(std::move(request), ranks);
  layout.construct();
  return layout;
}

Layout::Layout(Request request, Rank ranks)
    : request_(std::move(request))
    , extents_(ranks) {}

Rank Layout::ranks() const noexcept {
  return static_cast<Rank>(extents_.size());
}

const Request& Layout::request() const noexcept {
  return request_;
}

const std::vector<Extent>& Layout::extents() const noexcept {
  return extents_;
}

const Extent& Layout::at(Rank rank) const {
  detail::check_rank(rank, ranks());
  return extents_[rank];
}

const std::vector<Block>& Layout::blocks() const noexcept {
  return blocks_;
}

std::size_t Layout::input_bytes() const noexcept {
  return input_bytes_;
}

std::size_t Layout::output_bytes() const noexcept {
  return output_bytes_;
}

void Layout::append(Rank source, Rank destination, std::size_t elements) {
  const auto bytes = detail::multiply(element_bytes(request_.type), elements);
  const std::size_t input_offset = extents_[source == every_rank ? 0 : source].input_bytes;
  const std::size_t output_offset = extents_[destination == every_rank ? 0 : destination].output_bytes;
  auto input = [&](Rank rank) {
    auto& amount = extents_[rank].input_bytes;
    detail::invariant(amount == input_offset, "misaligned replicated inputs");
    amount = detail::addressable(detail::add(amount, bytes));
    input_bytes_ = detail::add(input_bytes_, bytes);
  };
  auto output = [&](Rank rank) {
    auto& amount = extents_[rank].output_bytes;
    detail::invariant(amount == output_offset, "misaligned replicated outputs");
    amount = detail::addressable(detail::add(amount, bytes));
    output_bytes_ = detail::add(output_bytes_, bytes);
  };
  if (source == every_rank) {
    for (Rank rank = 0; rank < ranks(); ++rank) {
      input(rank);
    }
  } else {
    input(source);
  }
  if (destination == every_rank) {
    for (Rank rank = 0; rank < ranks(); ++rank) {
      output(rank);
    }
  } else {
    output(destination);
  }
  blocks_.push_back({source, destination, input_offset, output_offset, elements});
}

void Layout::construct() {
  const auto count = [&](std::size_t index) {
    return request_.counts.empty() ? request_.count : request_.counts[index];
  };
  const auto root = request_.root;
  switch (request_.operation) {
  case Operation::all_reduce:
    append(every_rank, every_rank, request_.count);
    break;
  case Operation::reduce:
    append(every_rank, root, request_.count);
    break;
  case Operation::broadcast:
    append(root, every_rank, request_.count);
    break;
  case Operation::reduce_scatter:
    for (Rank destination = 0; destination < ranks(); ++destination) {
      append(every_rank, destination, count(destination));
    }
    break;
  case Operation::all_gather:
    for (Rank source = 0; source < ranks(); ++source) {
      append(source, every_rank, count(source));
    }
    break;
  case Operation::all_to_all:
    // Visiting source-major order also visits sources at each receiver
    // in rank order, so each rank's two cursors advance independently.
    for (Rank source = 0; source < ranks(); ++source) {
      for (Rank destination = 0; destination < ranks(); ++destination) {
        append(source, destination, count(source * ranks() + destination));
      }
    }
    break;
  case Operation::scatter:
    for (Rank destination = 0; destination < ranks(); ++destination) {
      append(root, destination, count(destination));
    }
    break;
  case Operation::gather:
    for (Rank source = 0; source < ranks(); ++source) {
      append(source, root, count(source));
    }
    break;
  case Operation::send_receive:
    append(root, request_.destination, request_.count);
    break;
  }
}

} // namespace aigpu::ccl
