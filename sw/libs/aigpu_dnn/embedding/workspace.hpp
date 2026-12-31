// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "plan.hpp"
#include "routing.hpp"

namespace aigpu::dnn::embedding {

/// Host locations for the immutable inputs, the compact table upload,
/// and typed result staging. Each instance holds one live request.
class Workspace {
public:
  static Status prepare(const Plan& plan, Arrays arrays, Workspace& result) {
    Status status = plan.check(arrays);
    if (status != Status::ok) {
      return status;
    }
    Workspace storage;
    storage.plan_ = plan;
    storage.arrays_ = arrays;
    auto request = plan.request();
    if (!finite(arrays.samples, plan.address(weights).bytes / sizeof(float))
        || !finite(arrays.upstream, plan.address(derivatives).bytes / sizeof(float))) {
      return Status::nonfinite;
    }
    status = Routing::build(request, {arrays.indices, request.config.tokens},
                            {arrays.offsets, request.offset_count()}, storage.routing_);
    if (status == Status::ok) {
      status = storage.prepare_table();
    }
    if (status == Status::ok) {
      storage.stage();
      result = std::move(storage);
    }
    return status;
  }

  Cardinality count() const {
    return routing_.view().count;
  }

  Views views() & {
    Views v;
    Index index = routing_.view();
    v[norm_records] = location(norms_);
    v[destinations] = location(output_);
    v[table_gradient] = location(table_);
    v[sample_gradient] = location(samples_);
    v[replacements] = location(updated_);
    v[winners] = location(source_);
    v[token_records] = index.tokens;
    v[positions] = index.order;
    v[row_groups] = index.groups;
    v[bag_records] = index.bags;
    v[weights] = memory(arrays_.samples, plan_.address(weights).bytes / sizeof(float));
    v[derivatives] = memory(arrays_.upstream, plan_.address(derivatives).bytes / sizeof(float));
    if (index.request.compact_table()) {
      v[payload] = location(compact_);
      v[metadata] = location(scales_);
    } else if (index.request.physical_rows()) {
      v[payload] = memory(static_cast<const uint8_t*>(arrays_.table), plan_.resident().data_bytes);
      v[metadata] = memory(arrays_.scales, plan_.resident().scale_bytes);
    }
    return v;
  }

  Status publish() const {
    if (!plan_.ready()) {
      return Status::wrong_order;
    }
    Index index = routing_.view();
    Cursor cursor;
    Status status = Cursor::open(index, cursor);
    Counts summary{index.count.active, index.count.unique, index.count.touched, index.count.empty, 0, 0, 0};
    if (status == Status::ok) {
      status = inspect(index, cursor, summary);
    }
    if (status != Status::ok) {
      return status;
    }
    export_to(output_, arrays_.output);
    export_to(table_, arrays_.d_table);
    export_to(samples_, arrays_.d_samples);
    export_to(updated_, arrays_.updated);
    export_to(ids_, arrays_.row_ids);
    if (index.request.has(AIGPU_EMB_SOURCE)) {
      export_to(source_, arrays_.source);
    }
    *arrays_.summary = summary;
    return Status::ok;
  }

private:
  Plan plan_;
  Arrays arrays_{};
  Routing routing_;
  std::vector<uint8_t> compact_;
  std::vector<uint8_t> scales_;
  std::vector<Norm> norms_;
  std::vector<float> output_;
  std::vector<float> table_;
  std::vector<float> samples_;
  std::vector<float> updated_;
  std::vector<uint32_t> source_;
  std::vector<uint32_t> ids_;

  static bool finite(const float* data, size_t count) {
    for (size_t i = 0; i < count; ++i) {
      if (!kernels::finite(data[i])) {
        return false;
      }
    }
    return true;
  }

  template <typename T>
  static void export_to(const std::vector<T>& data, T* output) {
    if (!data.empty()) {
      std::copy_n(data.data(), data.size(), output);
    }
  }

  /// Whole packed lines retain block metadata and their original
  /// padding. Copying selected columns of a scaled line would change
  /// the quantization groups, so such layouts stay in original order.
  Status prepare_table() {
    Index index = routing_.view();
    if (!index.request.compact_table()) {
      return Status::ok;
    }
    Cursor cursor;
    Status status = Cursor::open(index, cursor);
    if (status != Status::ok) {
      return status;
    }
    auto capacity = plan_.resident();
    compact_.resize(capacity.data_bytes);
    scales_.resize(capacity.scale_bytes);
    const auto* source = static_cast<const uint8_t*>(arrays_.table);
    size_t bytes = capacity.line_bytes;
    size_t metadata_bytes = capacity.scales_per_line;
    for (size_t slot = 0; slot < index.count.touched; ++slot) {
      Group group;
      status = cursor.group(slot, group);
      if (status != Status::ok) {
        return status;
      }
      std::copy_n(source + group.row * bytes, bytes, compact_.data() + slot * bytes);
      if (metadata_bytes) {
        std::copy_n(arrays_.scales + group.row * metadata_bytes, metadata_bytes,
                    scales_.data() + slot * metadata_bytes);
      }
    }
    return Status::ok;
  }

  void stage() {
    Sizes sizes = plan_.sizes();
    norms_.resize(plan_.address(norm_records).bytes / sizeof(Norm));
    output_.resize(sizes.output);
    table_.resize(sizes.d_table);
    samples_.resize(sizes.d_samples);
    updated_.resize(sizes.updated);
    source_.resize(plan_.address(winners).bytes / sizeof(uint32_t), missing);
    ids_.resize(sizes.row_ids, missing);
    if (ids_.empty()) {
      return;
    }
    Index index = routing_.view();
    size_t bound = index.request.clipping() ? index.count.touched : index.count.unique;
    const auto groups = index.groups.as<const Group>();
    for (size_t slot = 0; slot < bound; ++slot) {
      ids_[slot] = groups[slot].row;
    }
  }

  Status inspect(const Index& index, const Cursor& cursor, Counts& summary) const {
    if (!finite(output_.data(), output_.size()) || !finite(table_.data(), table_.size())
        || !finite(samples_.data(), samples_.size()) || !finite(updated_.data(), updated_.size())) {
      return Status::nonfinite;
    }
    size_t width = index.request.config.width;
    if (index.request.compact_gradient()) {
      for (size_t i = index.count.unique * width; i < table_.size(); ++i) {
        if (table_[i] != 0) {
          return Status::malformed;
        }
      }
    }
    for (size_t i = index.count.touched * width; i < updated_.size(); ++i) {
      if (updated_[i] != 0) {
        return Status::malformed;
      }
    }
    for (size_t slot = 0; slot < norms_.size(); ++slot) {
      const auto& norm = norms_[slot];
      Status status = norm.check(index.request, ids_[slot]);
      if (status != Status::ok) {
        return status;
      }
      summary.peak_norm = kernels::maximum(summary.peak_norm, norm.length);
      summary.clipped += norm.clipped;
    }
    if (index.request.has(AIGPU_EMB_SOURCE)) {
      for (size_t i = 0; i < source_.size(); ++i) {
        Bag bag;
        Status status = cursor.bag(i / width, bag);
        uint32_t position = source_[i];
        if (status != Status::ok || (position == missing) != (bag.active == 0)) {
          return Status::malformed;
        }
        if (position != missing) {
          Token token;
          status = cursor.token(position, token);
          if (status != Status::ok || token.bag != i / width || index.request.padding(token.row)) {
            return Status::malformed;
          }
        }
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::embedding
