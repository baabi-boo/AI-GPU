// SPDX-License-Identifier: Apache-2.0
#include "fit.hpp"

namespace aigpu::blas::weights {
namespace detail {
namespace {

Status sources(const Shape& s, const Pack& a, size_t& elements) {
  if (a.trials > 128 || !kernels::finite(a.minimum)
      || (a.trials > 1 ? !(a.minimum > 0 && a.minimum < 1) : a.minimum != 0)) {
    return Status::invalid_argument;
  }
  if (!kernels::checked_mul(s.rows, s.cols, elements)) {
    return Status::overflow;
  }
  Status status = exact(a.weight, elements, elements);
  if (status == Status::ok && a.importance) {
    status = exact(a.importance, s.cols, s.cols);
  }
  if (status == Status::ok) {
    size_t count = ordered(s) ? s.cols : 0;
    status = exact(a.order, count, count);
  }
  return status;
}

Status validate(const Shape& s, const Pack& a, const Sizes& sizes, Span<uint8_t> image,
                Statistics* statistics) {
  size_t elements;
  Status status = sources(s, a, elements);
  if (status == Status::ok) {
    status = exact(image.data, image.size, sizes.image_bytes);
  }
  if (status == Status::ok && statistics) {
    status = exact(statistics, 1, 1);
  }
  if (status != Status::ok) {
    return status;
  }
  auto overlaps = [&](kernels::Region out) {
    return out.overlaps(range(&s, 1)) || out.overlaps(range(&a, 1))
        || out.overlaps(range(a.weight, elements))
        || out.overlaps(range(a.order, a.order ? s.cols : 0))
        || out.overlaps(range(a.importance, a.importance ? s.cols : 0));
  };
  auto packed = image.region(image.size);
  auto metrics = range(statistics, statistics ? 1 : 0);
  if (overlaps(packed) || overlaps(metrics) || packed.overlaps(metrics)) {
    return Status::overlap;
  }
  for (size_t i = 0; i < elements; ++i) {
    if (!kernels::finite(a.weight[i])) {
      return Status::nonfinite;
    }
  }
  if (a.importance) {
    for (size_t i = 0; i < s.cols; ++i) {
      if (!kernels::finite(a.importance[i]) || a.importance[i] < 0) {
        return Status::invalid_argument;
      }
    }
  }
  return Status::ok;
}

class Group {
public:
  Group(const Shape& s, const Pack& args, Writer& writer, size_t row, size_t group)
      : shape_(s), args_(args), writer_(writer), entry_(writer.entry(row, group)),
        row_(args.weight + row * s.cols), base_(group * s.group), count_(group_size(s, group)) {}

  void emit(Loss& result) {
    Exceptions exact;
    if (shape_.outliers) {
      for (size_t j = 0; j < count_; ++j) {
        size_t col = writer_.logical(base_ + j);
        double value = row_[col];
        exact.consider(shape_.outliers, j, value * value * importance(col));
      }
      exact.order();
    }
    Range domain;
    size_t next = 0;
    for (size_t j = 0; j < count_; ++j) {
      if (exact.contains(next, j)) {
        ++next;
      } else {
        domain.add(row_[writer_.logical(base_ + j)]);
      }
    }
    Affine params = fit(shape_, domain, 1);
    if (args_.trials > 1 && domain.low != domain.high) {
      result.totals.clipped_groups += search(domain, exact, params);
    }
    entry_.affine(params.scale, params.zero);
    next = 0;
    for (size_t j = 0; j < count_; ++j) {
      size_t col = writer_.logical(base_ + j);
      float value = row_[col];
      if (exact.contains(next, j)) {
        entry_.preserve(next++, static_cast<uint32_t>(j), value);
        entry_.code(j, params.zero);
        result.observe(value, value, importance(col));
        ++result.totals.overrides;
      } else {
        auto sample = quantize(shape_, params, value);
        entry_.code(j, sample.code);
        result.observe(sample.decoded, value, importance(col));
      }
    }
  }

private:
  const Shape& shape_;
  const Pack& args_;
  Writer& writer_;
  Entry entry_;
  const float* row_;
  size_t base_;
  size_t count_;

  double importance(size_t logical) const {
    return args_.importance ? args_.importance[logical] : 1;
  }

  double loss(const Exceptions& exact, Affine params) const {
    dnn::Total error;
    size_t next = 0;
    for (size_t j = 0; j < count_; ++j) {
      if (exact.contains(next, j)) {
        ++next;
        continue;
      }
      size_t col = writer_.logical(base_ + j);
      float x = row_[col];
      double delta = double(quantize(shape_, params, x).decoded) - x;
      error.add(delta * delta * importance(col));
    }
    return error.value();
  }

  bool search(Range domain, const Exceptions& exact, Affine& best) const {
    double error = loss(exact, best);
    bool clipped = false;
    for (size_t i = 1; i < args_.trials && error > 0; ++i) {
      // Keep the final fraction positive even for a subnormal minimum.
      double remainder = double(args_.trials - 1 - i) / (args_.trials - 1);
      double factor = args_.minimum + remainder * (1. - args_.minimum);
      auto candidate = fit(shape_, domain, factor);
      double score = loss(exact, candidate);
      if (score < error) {
        error = score;
        best = candidate;
        clipped = true;
      }
    }
    return clipped;
  }
};

} // namespace
} // namespace detail

Status pack(const Shape& s, const Pack& a, Span<uint8_t> image, Statistics* statistics) {
  Sizes sizes;
  Status status = requirements(s, sizes);
  if (status == Status::ok) {
    status = detail::validate(s, a, sizes, image, statistics);
  }
  if (status != Status::ok) {
    return status;
  }
  detail::Writer writer(s, sizes);
  if (ordered(s)) {
    for (size_t i = 0; i < s.cols; ++i) {
      status = writer.assign(i, a.order[i]);
      if (status != Status::ok) {
        return status;
      }
    }
  }
  detail::Loss loss;
  for (size_t row = 0; row < s.rows; ++row) {
    for (size_t group = 0; group < sizes.groups; ++group) {
      detail::Group(s, a, writer, row, group).emit(loss);
    }
  }
  status = writer.commit(image);
  if (status == Status::ok && statistics) {
    *statistics = loss.statistics();
  }
  return status;
}

} // namespace aigpu::blas::weights
