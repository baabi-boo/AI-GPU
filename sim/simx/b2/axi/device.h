// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "pair.h"
#include "hbm/experiment.h"

namespace vortex::b2::axi {

/// Registered endpoints on all five streams in both ports and on
/// management. A reply retires on enqueue into its transport.
class Device : public SimObject<Device>, public hbm::Physical {
public:
  Device(const SimContext& context, const std::string& name,
         const hbm::Layout& layout, const hbm::Timing& timing, uint32_t depth);

  SimChannel<SetWindow> proposals;
  SimChannel<Acknowledgement> receipts;
  Ports<Header> writes;
  Ports<Payload> data;
  Ports<WriteReply> write_replies;
  Ports<Header> reads;
  Ports<ReadReply> read_replies;

  const Pair& view() const {
    return model_;
  }

  Input input() const;

  bool pending_data() const {
    return model_.busy();
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<Device>;

private:
  Pair model_;
};

using Stack = hbm::TimedStack<Device>;

struct Sample {
  Input input;
  Output output;
  hbm::Sample native;

  void capture(const Device& device);
};

} // namespace vortex::b2::axi
