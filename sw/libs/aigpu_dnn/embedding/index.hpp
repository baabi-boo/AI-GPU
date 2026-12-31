// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "request.hpp"

namespace aigpu::dnn::embedding {

/// Position within a stable list of occurrences and its output segment.
/// Slots index the compact set of distinct rows, including any padding.
struct Token {
  uint32_t row = missing;
  uint32_t slot = missing;
  uint32_t bag = missing;
  uint32_t rank = missing;
};

struct Group {
  uint32_t row = missing;
  uint32_t start = 0;
  uint32_t count = 0;

  bool includes(size_t index) const {
    return index >= start && index - start < count;
  }
};

struct Bag {
  uint32_t start = 0;
  uint32_t count = 0;
  uint32_t active = 0;

  size_t end() const {
    return size_t(start) + count;
  }

  bool includes(size_t position) const {
    return position >= start && position - start < count;
  }
};

struct Cardinality {
  uint32_t active = 0;
  uint32_t unique = 0;
  uint32_t touched = 0;
  uint32_t empty = 0;

  Status check(const Request& request) const {
    const auto& config = request.config;
    if (active > config.tokens || unique > active || unique > touched
        || touched > request.capacity() || empty > config.bags) {
      return Status::malformed;
    }
    bool padded = active < config.tokens;
    if ((padded && !request.has(AIGPU_EMB_PADDING))
        || touched - unique != static_cast<uint32_t>(padded)
        || bool(active) != bool(unique) || bool(config.tokens) != bool(touched)
        || (!request.lookup() && (config.bags - empty > active || (!active && empty != config.bags)))) {
      return Status::malformed;
    }
    if (request.has(AIGPU_EMB_PADDING) && unique == config.rows) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

/// Immutable index shared by lookup, renormalization and pullback.
/// Forward traverses tokens in their original order. Table gradients
/// traverse groups, avoiding atomics even for highly repeated rows.
struct alignas(8) Index {
  Request request;
  Cardinality count;
  Buffer tokens;
  Buffer order;
  Buffer groups;
  Buffer bags;

  bool overlaps(Region region) const {
    return tokens.region().overlaps(region) || order.region().overlaps(region)
        || groups.region().overlaps(region) || bags.region().overlaps(region);
  }

  bool overlaps(const Tensor& tensor) const {
    return overlaps(tensor.data.region()) || overlaps(tensor.scales.region());
  }

  Status check() const {
    Status status = request.check();
    if (status == Status::ok) {
      status = count.check(request);
    }
    if (status == Status::ok) {
      status = storage<Token>(tokens, request.config.tokens);
    }
    if (status == Status::ok) {
      status = storage<uint32_t>(order, request.config.tokens);
    }
    if (status == Status::ok) {
      status = storage<Group>(groups, request.capacity());
    }
    if (status == Status::ok) {
      status = storage<Bag>(bags, request.config.bags);
    }
    if (status != Status::ok) {
      return status;
    }
    Buffer entries[] = {tokens, order, groups, bags};
    for (size_t i = 1; i < 4; ++i) {
      for (size_t j = 0; j < i; ++j) {
        if (entries[i].region().overlaps(entries[j].region())) {
          return Status::overlap;
        }
      }
    }
    return Status::ok;
  }
};

/// Bounds are checked before every dependent address. Full validation
/// also checks segment counts, sorting and both directions of the map.
class Cursor {
public:
  static Status open(const Index& index, Cursor& result) {
    Status status = index.check();
    if (status == Status::ok) {
      result.index_ = &index;
    }
    return status;
  }

  static Status open(const Index&&, Cursor&) = delete;

  Status group(size_t slot, Group& output) const {
    if (!index_ || slot >= index_->count.touched) {
      return Status::invalid_argument;
    }
    const auto& count = index_->count;
    const auto& config = index_->request.config;
    auto groups = index_->groups.as<const Group>();
    Group entry = groups[slot];
    if (entry.row >= config.rows || !entry.count || entry.start > config.tokens
        || entry.count > config.tokens - entry.start) {
      return Status::malformed;
    }
    if (slot == 0) {
      if (entry.start) {
        return Status::malformed;
      }
    } else {
      Group previous = groups[slot - 1];
      if (previous.start >= entry.start || previous.count != entry.start - previous.start
          || (slot < count.unique && previous.row >= entry.row)) {
        return Status::malformed;
      }
    }
    size_t end = size_t(entry.start) + entry.count;
    bool pad = index_->request.padding(entry.row);
    if (pad != (slot == count.unique) || (pad && entry.start != count.active)
        || (slot + 1 == count.unique && end != count.active)
        || (slot + 1 == count.touched && end != config.tokens)) {
      return Status::malformed;
    }
    output = entry;
    return Status::ok;
  }

  Status bag(size_t segment, Bag& output) const {
    if (!index_ || segment >= index_->request.output_rows()) {
      return Status::invalid_argument;
    }
    if (index_->request.lookup()) {
      Token value = index_->tokens.as<const Token>()[segment];
      if (value.row >= index_->request.config.rows || value.bag != segment) {
        return Status::malformed;
      }
      output = {static_cast<uint32_t>(segment), 1, uint32_t(!index_->request.padding(value.row))};
      return Status::ok;
    }
    auto entries = index_->bags.as<const Bag>();
    Bag result = entries[segment];
    const auto& config = index_->request.config;
    if (result.start > config.tokens || result.count > config.tokens - result.start
        || result.active > result.count || (!segment && result.start)
        || (segment + 1 == config.bags && result.end() != config.tokens)) {
      return Status::malformed;
    }
    if (segment) {
      Bag previous = entries[segment - 1];
      if (previous.start > result.start || previous.count != result.start - previous.start) {
        return Status::malformed;
      }
    }
    output = result;
    return Status::ok;
  }

  Status token(size_t position, Token& output) const {
    if (!index_ || position >= index_->request.config.tokens) {
      return Status::invalid_argument;
    }
    Token value = index_->tokens.as<const Token>()[position];
    if (value.slot >= index_->count.touched || value.bag >= index_->request.output_rows()) {
      return Status::malformed;
    }
    Group row;
    Status status = group(value.slot, row);
    if (status != Status::ok) {
      return status;
    }
    if (value.row != row.row || value.rank >= row.count) {
      return Status::malformed;
    }
    size_t ordinal = size_t(row.start) + value.rank;
    auto order = index_->order.as<const uint32_t>();
    if (order[ordinal] != position || (value.rank && order[ordinal - 1] >= position)) {
      return Status::malformed;
    }
    Bag output_bag;
    status = bag(value.bag, output_bag);
    if (status != Status::ok || !output_bag.includes(position)) {
      return Status::malformed;
    }
    output = value;
    return Status::ok;
  }

  Status occurrence(size_t ordinal, size_t& position, Token& output) const {
    if (!index_ || ordinal >= index_->request.config.tokens) {
      return Status::invalid_argument;
    }
    size_t selected = index_->order.as<const uint32_t>()[ordinal];
    if (selected >= index_->request.config.tokens) {
      return Status::malformed;
    }
    Token value;
    Status status = token(selected, value);
    if (status != Status::ok) {
      return status;
    }
    Group row = index_->groups.as<const Group>()[value.slot];
    if (!row.includes(ordinal) || ordinal - row.start != value.rank) {
      return Status::malformed;
    }
    output = value;
    position = selected;
    return Status::ok;
  }

  /// Return a zero-length range for a legal but unreferenced row.
  Status range(size_t row, Group& output) const {
    if (!index_ || row >= index_->request.config.rows) {
      return Status::invalid_argument;
    }
    size_t start = 0;
    size_t stop = index_->count.unique;
    while (start < stop) {
      size_t middle = start + (stop - start) / 2;
      Group candidate;
      Status status = group(middle, candidate);
      if (status != Status::ok) {
        return status;
      }
      if (row == candidate.row) {
        output = candidate;
        return Status::ok;
      }
      if (row < candidate.row) {
        stop = middle;
      } else {
        start = middle + 1;
      }
    }
    output = {static_cast<uint32_t>(row), 0, 0};
    return Status::ok;
  }

  Status validate() const {
    if (!index_) {
      return Status::wrong_order;
    }
    const auto& request = index_->request;
    size_t active = 0;
    size_t empty = 0;
    for (size_t i = 0; i < request.output_rows(); ++i) {
      Bag segment;
      Status status = bag(i, segment);
      if (status != Status::ok) {
        return status;
      }
      size_t valid = 0;
      for (size_t position = segment.start; position < segment.end(); ++position) {
        Token value;
        status = token(position, value);
        if (status != Status::ok || value.bag != i) {
          return Status::malformed;
        }
        valid += !request.padding(value.row);
      }
      if (valid != segment.active) {
        return Status::malformed;
      }
      active += valid;
      empty += !valid && !request.lookup();
    }
    if (active != index_->count.active || empty != index_->count.empty) {
      return Status::malformed;
    }
    for (size_t i = 0; i < index_->count.touched; ++i) {
      Group entry;
      Status status = group(i, entry);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t i = 0; i < request.config.tokens; ++i) {
      Token value;
      size_t position;
      Status status = occurrence(i, position, value);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  const Index* index_ = nullptr;
};

static_assert(sizeof(Token) == 16 && sizeof(Bag) == 12 && sizeof(Group) == 12);
static_assert(sizeof(Cardinality) == 16 && sizeof(Index) == 128);

} // namespace aigpu::dnn::embedding
