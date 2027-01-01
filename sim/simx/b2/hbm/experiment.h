// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "device.h"

#include <functional>
#include <ostream>

namespace vortex::b2::hbm {

struct Signals {
  Feedback input;
  std::optional<Command> command;
  bool protocol_fault = false;
  bool overdue = false;
};

/// Native boundary before the active edge. A stalled payload remains
/// in the sample on every visible cycle until its actual transfer.
struct Sample {
  uint64_t cycle = 0;
  std::optional<Request> request;
  Admission admission = Admission::ready;
  std::optional<Response> response;
  bool response_ready = false;
  std::vector<Signals> channels;

  void capture(const Device& device);
  void capture(const Physical& pins, const Controller& model,
               const std::optional<Request>& offered, bool ready);
};

/// Emit a chronological CSV. Payloads use increasing address order.
class Trace {
public:
  explicit Trace(std::ostream& output);
  void operator()(const Sample& sample);

  /// Capture only status changes produced by the final executed edge.
  void finish(const Device& device);
  void finish(const Controller& model);

private:
  void process(const Sample& sample, bool terminal);
  void request(const Sample& sample);
  void response(const Sample& sample);
  void physical(uint64_t cycle, size_t index, const Signals& port);
  void status(uint64_t cycle, size_t index, const Signals& port);

  std::ostream& output_;
  std::vector<uint8_t> flags_;
  std::optional<uint64_t> previous_;
  bool finished_ = false;
};

struct Submission {
  Request request;
  uint64_t release = 0;
  bool fence_before = false;
};

struct Pause {
  uint64_t first;
  uint64_t end;
};

struct Traffic {
  std::vector<Submission> submissions;
  std::vector<Pause> pauses;
  uint64_t deadline = 1000000;

  void validate(const Layout& layout) const;
};

struct Lifetime {
  uint64_t sent = 0;
  uint64_t admitted = 0;
  uint64_t retired = 0;
  uint64_t received = 0;
  Response response{};
};

struct Report {
  std::vector<Lifetime> transfers;
  uint64_t elapsed = 0;
  uint64_t ingress_stalls = 0;
  uint64_t sink_stalls = 0;
  uint64_t fence_stalls = 0;
  uint64_t failed = 0;
  uint64_t corrected = 0;
  uint64_t reordered = 0;
  uint64_t peak_outstanding = 0;
};

using Observer = std::function<void(const Sample&)>;

/// Drive the external host endpoints of an isolated timed stack.
/// The caller initializes and ultimately tears down SimPlatform.
/// A timeout leaves the platform live for diagnosis, never for reset.
Report simulate(Stack& stack, const Traffic& traffic, const Observer& observer = {});

} // namespace vortex::b2::hbm
