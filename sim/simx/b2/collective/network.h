// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "engine.h"
#include "timed.h"

namespace vortex::b2::noc {

struct TreeTiming {
  uint32_t capacity = 2;
  uint32_t latency = 1;
  bool die = false;

  void validate() const;
};

/// One tree engine and four independently bounded registered ports.
/// The egress queue consumes an already registered collective flit.
class TreeSite : public SimObject<TreeSite> {
public:
  TreeSite(const SimContext& context, const std::string& name,
           const Geometry& geometry, uint32_t node, const TreeTiming& timing);

  SimChannel<TreeCommand> configuration;
  SimChannel<Contribution> contributions;
  SimChannel<Flit> incoming;
  SimChannel<Flit> outgoing;

  const Collectives& engine() const {
    return engine_;
  }

  uint64_t stalls() const {
    return stalls_;
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<TreeSite>;

private:
  TreeTiming timing_;
  Collectives engine_;
  uint64_t stalls_ = 0;
};

struct Distribution {
  uint32_t node = 0;
  uint16_t recipients = 0;
  Flit data;
};

/// A reference transport for collective experiments. Grants one
/// source per edge with atomic fanout. The root's selected scatter
/// word goes to the host only, without looping back into idle leaves.
class TreeBus : public SimObject<TreeBus> {
public:
  TreeBus(const SimContext& context, const std::string& name,
          const Geometry& geometry, const TreeTiming& timing);

  Ports<Flit> sources;
  Ports<Flit> targets;

  const std::optional<Distribution>& last() const {
    return last_;
  }

  uint64_t blocked() const {
    return blocked_;
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<TreeBus>;

private:
  uint16_t recipients(uint32_t node, const Header& header) const;
  bool available(uint16_t mask) const;

  Geometry geometry_;
  uint32_t latency_;
  uint32_t next_ = 0;
  uint64_t blocked_ = 0;
  std::optional<Distribution> last_;
};

/// Fixed topology for up to sixteen physical sites. All sites may
/// participate in multiple disjoint or overlapping collective groups.
class Forest {
public:
  Forest(const std::string& name, const Geometry& geometry, const TreeTiming& timing = {});

  const Geometry& geometry() const {
    return geometry_;
  }

  const TreeBus& bus() const {
    return *bus_;
  }

  TreeSite& operator[](uint32_t node) const;

  bool busy() const;

private:
  Geometry geometry_;
  TreeBus::Ptr bus_;
  Nodes<TreeSite::Ptr> nodes_{};
};

} // namespace vortex::b2::noc
