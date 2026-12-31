// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "problem.hpp"

namespace aigpu::dnn::spatial {

/// [batch, channel, site, tap] keeps a sliding patch contiguous and
/// retains the exact multiplicity of repeated edges. In the transposed
/// storage convention the last two dimensions instead read [tap, site].
struct Patches {
  size_t channels;
  size_t sites;
  size_t taps;
  bool tap_major;

  size_t offset(size_t batch, size_t channel, size_t site, size_t tap) const {
    size_t plane = batch * channels + channel;
    return tap_major ? (plane * taps + tap) * sites + site
                     : (plane * sites + site) * taps + tap;
  }

  void decode(size_t index, size_t& batch, size_t& channel, size_t& site, size_t& tap) const {
    if (tap_major) {
      site = index % sites;
      tap = index / sites % taps;
    } else {
      tap = index % taps;
      site = index / taps % sites;
    }
    channel = index / sites / taps % channels;
    batch = index / sites / taps / channels;
  }
};

class Extract {
public:
  Extract(const Walk& walk, const Tensor& image, const Patches& patches)
      : walk_(walk), image_(image), patches_(patches) {}

  Extract(const Walk&&, const Tensor&, const Patches&) = delete;

  Status read(Span<const float> image, size_t index, double& value) const {
    if (!patches_.channels || patches_.sites != walk_.grid().right
        || patches_.taps != walk_.grid().taps || image_.spatial != walk_.grid().left
        || image_.channels != patches_.channels || !walk_.grid().rank) {
      return Status::invalid_shape;
    }
    size_t batch, channel, site, tap;
    patches_.decode(index, batch, channel, site, tap);
    if (batch >= image.size / image_.spatial / image_.channels || !image.data) {
      return Status::insufficient_storage;
    }
    size_t source;
    Status status = walk_.source(site, tap, source);
    if (status == Status::ok) {
      value = source == image_.spatial ? 0 : image[image_.offset(batch, channel, source)];
    }
    return status;
  }

private:
  const Walk& walk_;
  Tensor image_;
  Patches patches_;
};

} // namespace aigpu::dnn::spatial
