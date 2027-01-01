// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "formatter.h"
#include "mapper.h"
#include "timed.h"

namespace vortex::b2::tmem {

/// Activity at one bounded ingress and egress. A cycle may accept a
/// request while delivering a prior result.
struct StreamActivity {
  uint64_t accepted = 0;
  uint64_t delivered = 0;
  uint64_t held_input = 0;
  uint64_t held_output = 0;
  uint64_t occupied = 0;
  uint64_t cycles = 0;

  void sample(bool offered, bool accepted_now, bool valid, bool ready, bool busy);
};

/// Vector format conversion with registered channel backpressure.
class TransformStream : public SimObject<TransformStream> {
public:
  TransformStream(const SimContext& context, const std::string& name, uint32_t depth);

  SimChannel<Input> requests;
  SimChannel<Output> results;

  const Formatter& view() const {
    return model_;
  }

  const StreamActivity& activity() const {
    return activity_;
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<TransformStream>;

private:
  Formatter model_;
  StreamActivity activity_;
};

/// A registered mapper in a one-entry elastic shell. An unavailable
/// downstream slot holds the last batch and blocks a replacement.
class MapStream : public SimObject<MapStream> {
public:
  MapStream(const SimContext& context, const std::string& name, uint32_t depth);

  SimChannel<AddressBatch> requests;
  SimChannel<Mapped> results;

  const Mapper& view() const {
    return model_;
  }

  bool occupied() const {
    return occupied_;
  }

  const StreamActivity& activity() const {
    return activity_;
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<MapStream>;

private:
  Mapper model_;
  bool occupied_ = false;
  StreamActivity activity_;
};

} // namespace vortex::b2::tmem
