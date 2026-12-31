// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"

namespace aigpu::flash::latent {

/// The score contracts an absorbed query with two disjoint physical
/// vectors. Only the latent vector enters the online numerator. No
/// concatenated keys or per-head history are allocated for inference.
struct alignas(8) Source {
  Rules rules;
  Tensor absorbed;
  Cache cache;

  Status check() const {
    Status status = rules.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& grid = rules.grid();
    if (grid.kv_heads != 1 || grid.width <= grid.values) {
      return Status::invalid_shape;
    }
    status = grid.check_query(absorbed);
    if (status != Status::ok) {
      return status;
    }
    if (!rules.rotary.absent() && rules.rotary.first_feature < grid.values) {
      return Status::invalid_shape;
    }
    Geometry storage = grid;
    storage.width = grid.values;
    storage.values = grid.width - grid.values;
    return cache.check(storage);
  }

  bool overlaps(Region region) const {
    return rules.overlaps(region) || absorbed.overlaps(region) || cache.overlaps(region);
  }

  class Reader {
  public:
    static Status open(const Source& source, Reader& output) {
      Status status = source.check();
      if (status != Status::ok) {
        return status;
      }
      Reader next;
      next.source_ = &source;
      status = Transform::open(source.rules, next.transform_);
      if (status != Status::ok) {
        return status;
      }
      Rotary rotary = source.rules.rotary;
      status = HeadReader::open(source.absorbed, rotary, next.queries_);
      if (status != Status::ok) {
        return status;
      }
      status = tensor::Reader::open(source.cache.latent, next.latent_);
      if (status != Status::ok) {
        return status;
      }
      if (!rotary.absent()) {
        rotary.first_feature -= source.rules.grid().values;
      }
      status = HeadReader::open(source.cache.positions, rotary, next.positions_);
      if (status == Status::ok) {
        output = next;
      }
      return status;
    }

    static Status open(const Source&&, Reader&) = delete;

    Status score(const Row& row, size_t key, Score& output) const {
      size_t physical;
      Status status = resolve(row.query, key, physical);
      if (status != Status::ok) {
        return status;
      }
      const Geometry& grid = source_->rules.grid();
      const auto& query = row.query;
      dnn::Total dot;
      for (size_t r = 0; r < grid.values; ++r) {
        double q;
        status = queries_.read(query.row, query.position, r, q);
        if (status != Status::ok) {
          return status;
        }
        float k;
        status = latent_.read(physical, r, k);
        if (status != Status::ok) {
          return status;
        }
        dot.add(q * k);
      }
      uint32_t position = query.sequence.key_position(key);
      for (size_t c = grid.values; c < grid.width; ++c) {
        double q;
        status = queries_.read(query.row, query.position, c, q);
        if (status != Status::ok) {
          return status;
        }
        double k;
        status = positions_.read(physical, position, c - grid.values, k);
        if (status != Status::ok) {
          return status;
        }
        dot.add(q * k);
      }
      return transform_.apply(row, key, dot.value(), output);
    }

    Status value(const Query& query, size_t key, size_t channel, double& output) const {
      size_t physical;
      Status status = resolve(query, key, physical);
      if (status != Status::ok) {
        return status;
      }
      float value;
      status = latent_.read(physical, channel, value);
      if (status == Status::ok) {
        output = value;
      }
      return status;
    }

  private:
    const Source* source_ = nullptr;
    Transform transform_;
    HeadReader queries_;
    tensor::Reader latent_;
    HeadReader positions_;

    Status resolve(const Query& query, size_t key, size_t& physical) const {
      if (!source_) {
        return Status::invalid_argument;
      }
      return source_->cache.resolve(source_->rules.grid(), query.index.batch,
                                    query.sequence.keys, key, physical);
    }
  };
};

using Attention = flash::Forward<Source>;
using Partial = flash::PartialForward<Source>;
using AttentionLaunch = tensor::Launch<Attention>;
using PartialLaunch = tensor::Launch<Partial>;

static_assert(sizeof(Source) == 632 && sizeof(AttentionLaunch) == 752 && sizeof(PartialLaunch) == 712);

} // namespace aigpu::flash::latent
