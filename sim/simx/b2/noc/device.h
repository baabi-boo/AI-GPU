// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "receiver.h"
#include "transmitter.h"
#include "timed.h"

namespace vortex::b2::noc {

struct Setup {
  uint32_t node = 0;
  uint32_t capacity = 2;
  Policy policy;
  Placement placement;
  uint8_t injection = 0;
  bool serialize_replies = false;

  void validate(const Geometry& geometry) const;
};

/// Three independent registered channels. Sending transfers only
/// offered and currently accepted streams, never an all-or-none bundle.
class Interface {
public:
  Interface(SimObjectBase* owner, uint32_t capacity);
  Interface(const Interface&) = delete;
  Interface& operator=(const Interface&) = delete;

  SimChannel<Request> requests;
  SimChannel<Snoop> snoops;
  SimChannel<Response> responses;

  Ready ready() const;
  Messages peek(bool include_response = true) const;
  Messages receive(Ready take);
  Ready send(const Messages& messages);
  void bind(Interface& sink);
  void check_free() const;
};

/// Retimed data in one direction and credit returns in the other.
/// A registered delay means the link can carry one beat every cycle
/// even when endpoints were elaborated in the opposite order.
class Cable {
public:
  Cable(SimObjectBase* owner, uint32_t delay);
  Cable(const Cable&) = delete;
  Cable& operator=(const Cable&) = delete;

  SimChannel<Flit> flits;
  SimChannel<uint8_t> returns;

  uint32_t delay() const {
    return delay_;
  }

  void connect(Cable& downstream);
  void check_free() const;

private:
  uint32_t delay_;
};

struct Transit {
  Link forwarded;
  bool error = false;
  bool multiple = false;
};

/// Header-only monitor. An even nonzero syndrome sets poison before
/// the next register. Neither check byte is rewritten in transit.
Transit monitor(const Link& offered);

struct LinkStats {
  uint32_t flits = 0;
  uint32_t errors = 0;
  bool sticky = false;
};

class Terminal : public SimObject<Terminal> {
public:
  Terminal(const SimContext& context, const std::string& name, const Geometry& geometry,
           const Setup& setup, uint32_t delay);

  Interface ingress;
  Interface egress;
  Cable inbound;
  Cable outbound;

  Injection injection() const;
  Ejection ejection() const;

  const Transmitter& tx() const {
    return tx_;
  }

  const Receiver& rx() const {
    return rx_;
  }

  const LinkStats& link() const {
    return link_;
  }

  uint32_t depth() const {
    return depth_;
  }

  bool busy() const {
    return tx_.busy() || rx_.busy();
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<Terminal>;

private:
  void transfer(const Transmission& tx, const Reception& rx);

  Setup setup_;
  uint32_t depth_;
  Transmitter tx_;
  Receiver rx_;
  LinkStats link_{};
};

struct Sample {
  Injection input;
  Transmission transmitted;
  Ejection arrivals;
  Reception received;
  LinkStats link;

  void capture(const Terminal& terminal);
};

/// A pair of directly connected terminals. Every packet crosses once,
/// irrespective of its destination or multicast mask.
class Duplex {
public:
  Duplex(const std::string& name, const Geometry& geometry,
         const std::array<Setup, 2>& endpoints, uint32_t delay = 1);

  Terminal& operator[](size_t index) const {
    return *nodes_.at(index);
  }

  bool busy() const;
  bool balanced() const;

private:
  std::array<Terminal::Ptr, 2> nodes_;
};

} // namespace vortex::b2::noc
