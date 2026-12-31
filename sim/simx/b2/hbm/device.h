// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "controller.h"
#include "media.h"
#include "timed.h"

namespace vortex::b2::hbm {

class Device : public SimObject<Device> {
public:
  Device(const SimContext& context, const std::string& name, const Layout& layout,
         const Timing& timing, uint32_t depth);

  SimChannel<Request> requests;
  SimChannel<Response> responses;
  Ports<Command> commands;
  Ports<Completion> completions;

  const Controller& view() const {
    return model_;
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<Device>;

private:
  Controller model_;
  std::vector<Feedback> inputs_;
  std::vector<std::optional<Command>> transfers_;
};

class Backing : public SimObject<Backing> {
public:
  Backing(const SimContext& context, const std::string& name, Media media, uint32_t depth);

  SimChannel<Command> commands;
  SimChannel<Completion> completions;

  const Media& view() const {
    return media_;
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<Backing>;

private:
  Media media_;
};

struct StackConfig {
  Geometry geometry{};
  Timing timing{};
  MediaTiming service{};
  uint32_t depth = 2;
  std::vector<Seed> image;
  std::vector<Fault> faults;
};

/// Elaboration handles for one controller and independent physical
/// endpoints. Only the host may inspect these handles between ticks.
class Stack {
public:
  Stack(const std::string& name, const StackConfig& config);

  Device& controller() const {
    return *device_;
  }

  Backing& backing(uint32_t channel) const {
    return *backings_.at(channel);
  }

  /// Check alongside SimPlatform::idle() after consuming all results.
  bool pending_data() const;

private:
  Device::Ptr device_;
  std::vector<Backing::Ptr> backings_;
};

} // namespace vortex::b2::hbm
