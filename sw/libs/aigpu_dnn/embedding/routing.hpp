// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "index.hpp"

#include <algorithm>
#include <vector>

namespace aigpu::dnn::embedding {

template <typename T>
inline Buffer memory(const T* data, size_t count) {
  return {reinterpret_cast<uintptr_t>(data), count * sizeof(T)};
}

template <typename T>
inline Buffer location(const std::vector<T>& array) {
  return array.empty() ? Buffer{} : memory(array.data(), array.size());
}

/// Build both iteration orders without allocating a histogram of vocabulary
/// size. Explicit position tie-breaking gives a total order for std::sort
/// and makes each group reduce in the original minibatch order.
class Routing {
public:
  static Status build(const Request& request, Span<const uint32_t> indices,
                      Span<const uint32_t> offsets, Routing& output) {
    Status status = request.check();
    if (status == Status::ok) {
      status = indices.check(request.config.tokens);
    }
    if (status == Status::ok) {
      status = offsets.check(request.offset_count());
    }
    if (status != Status::ok) {
      return status;
    }
    if (request.config.tokens > PTRDIFF_MAX / sizeof(Token)
        || request.config.bags > PTRDIFF_MAX / sizeof(Bag)) {
      return Status::overflow;
    }
    Routing result;
    result.request_ = request;
    status = result.describe(indices, offsets);
    if (status == Status::ok) {
      result.group_by_row();
      Index index = result.view();
      Cursor cursor;
      status = Cursor::open(index, cursor);
      if (status == Status::ok) {
        status = cursor.validate();
      }
    }
    if (status == Status::ok) {
      output = std::move(result);
    }
    return status;
  }

  Index view() const & {
    return {request_, count_, location(tokens_), location(order_), location(groups_), location(bags_)};
  }

  Index view() const && = delete;

private:
  Request request_{};
  Cardinality count_{};
  std::vector<Token> tokens_;
  std::vector<uint32_t> order_;
  std::vector<Group> groups_;
  std::vector<Bag> bags_;

  Status describe(Span<const uint32_t> indices, Span<const uint32_t> offsets) {
    const auto& shape = request_.config;
    if (!request_.lookup() && (offsets[0] || offsets[shape.bags] != shape.tokens)) {
      return Status::invalid_argument;
    }
    tokens_.resize(shape.tokens);
    order_.resize(shape.tokens);
    bags_.resize(shape.bags);
    groups_.resize(request_.capacity());
    for (size_t position = 0; position < shape.tokens; ++position) {
      uint32_t row = indices[position];
      if (row >= shape.rows) {
        return Status::invalid_argument;
      }
      tokens_[position].row = row;
      tokens_[position].bag = position;
      order_[position] = position;
      count_.active += !request_.padding(row);
    }
    for (size_t segment = 0; segment < shape.bags; ++segment) {
      uint32_t start = offsets[segment];
      uint32_t end = offsets[segment + 1];
      if (end < start || end > shape.tokens) {
        return Status::invalid_argument;
      }
      Bag bag{start, end - start, 0};
      for (size_t i = start; i < end; ++i) {
        tokens_[i].bag = segment;
        bag.active += !request_.padding(tokens_[i].row);
      }
      bags_[segment] = bag;
      count_.empty += !bag.active;
    }
    return Status::ok;
  }

  void group_by_row() {
    std::sort(order_.begin(), order_.end(), [this](uint32_t left, uint32_t right) {
      uint32_t x = tokens_[left].row;
      uint32_t y = tokens_[right].row;
      if (x == y) {
        return left < right;
      }
      if (request_.padding(x) || request_.padding(y)) {
        return request_.padding(y);
      }
      return x < y;
    });
    for (size_t i = 0; i < order_.size(); ++i) {
      Token& token = tokens_[order_[i]];
      if (!i || token.row != groups_[count_.touched - 1].row) {
        auto& next = groups_[count_.touched++];
        next.row = token.row;
        next.start = i;
        count_.unique += !request_.padding(token.row);
      }
      token.slot = count_.touched - 1;
      token.rank = groups_[token.slot].count++;
    }
  }
};

} // namespace aigpu::dnn::embedding
