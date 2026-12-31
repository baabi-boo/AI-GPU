// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "controller.h"
#include "media.h"
#include "timed.h"

namespace vortex::b2::hbm {

/// Registered physical endpoints shared by controller variants.
/// Take the entire input snapshot before changing local model state.
class Physical {
public:
  Ports<Command> commands;
  Ports<Completion> completions;

  Feedback feedback(uint32_t channel) const;

protected:
  Physical(SimObjectBase* owner, const Layout& layout, uint32_t depth);
  const std::vector<Feedback>& collect(const Controller& controller);
  void transfer();

private:
  std::vector<Feedback> inputs_;
  std::vector<std::optional<Command>> transfers_;
};

class Device : public SimObject<Device>, public Physical {
public:
  Device(const SimContext& context, const std::string& name, const Layout& layout,
         const Timing& timing, uint32_t depth);

  SimChannel<Request> requests;
  SimChannel<Response> responses;

  const Controller& view() const {
    return model_;
  }

  bool pending_data() const {
    return model_.stats().live != 0;
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<Device>;

private:
  Controller model_;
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

  std::vector<Media> prepare_media() const;
};

/// Elaboration handles for one controller and independent physical
/// endpoints. Only the host may inspect these handles between ticks.
template <class Endpoint, class... Options>
class TimedStack {
public:
  TimedStack(const std::string& name, const StackConfig& config, const Options&... options) {
    auto media = config.prepare_media();
    device_ = Endpoint::Create(name, Layout(config.geometry), config.timing, config.depth, options...);
    backings_.reserve(media.size());
    for (uint32_t c = 0; c < media.size(); ++c) {
      auto label = name + ".media" + std::to_string(c);
      auto port = Backing::Create(label, std::move(media[c]), config.depth);
      device_->commands[c].bind(&port->commands);
      port->completions.bind(&device_->completions[c]);
      backings_.push_back(std::move(port));
    }
  }

  Endpoint& controller() const {
    return *device_;
  }

  Backing& backing(uint32_t channel) const {
    return *backings_.at(channel);
  }

  /// Check alongside SimPlatform::idle() after consuming all results.
  bool pending_data() const {
    if (device_->pending_data()) {
      return true;
    }
    for (const auto& backing : backings_) {
      if (backing->view().pending()) {
        return true;
      }
    }
    return false;
  }

private:
  typename Endpoint::Ptr device_;
  std::vector<Backing::Ptr> backings_;
};

using Stack = TimedStack<Device>;

} // namespace vortex::b2::hbm
