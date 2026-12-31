// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cstring>

namespace aigpu::b2::partition::impl {

Link::Link(Route route) {
  stats_.route = route;
}

RouteStatus Link::status() const {
  std::lock_guard<std::mutex> lock(mutex_);
  return stats_;
}

void Link::reserve(std::size_t bytes) {
  std::lock_guard<std::mutex> lock(mutex_);
  require(stats_.in_flight < stats_.route.packets, Code::queue_full, "peer packet limit");
  require(bytes <= stats_.route.staging_bytes - stats_.staged_bytes,
          Code::out_of_memory, "peer staging limit");
  ++stats_.in_flight;
  stats_.staged_bytes += bytes;
  stats_.peak_in_flight = std::max(stats_.peak_in_flight, stats_.in_flight);
  stats_.peak_staged_bytes = std::max(stats_.peak_staged_bytes, stats_.staged_bytes);
}

void Link::increment(std::uint64_t& field, std::uint64_t value) noexcept {
  if (value > UINT64_MAX - field) {
    field = UINT64_MAX;
    stats_.counter_saturated = true;
  } else {
    field += value;
  }
}

void Link::submitted() {
  std::lock_guard<std::mutex> lock(mutex_);
  increment(stats_.submitted);
}

void Link::finish(std::size_t bytes, bool accepted, bool delivered) noexcept {
  std::lock_guard<std::mutex> lock(mutex_);
  --stats_.in_flight;
  stats_.staged_bytes -= bytes;
  if (accepted) {
    if (delivered) {
      increment(stats_.delivered);
      increment(stats_.delivered_bytes, bytes);
    } else {
      increment(stats_.discarded);
    }
  }
}

namespace {

class Credit final {
public:
  Credit(std::shared_ptr<Link> link, std::size_t bytes)
      : link_(std::move(link))
      , bytes_(bytes) {
    link_->reserve(bytes_);
  }

  Credit(const Credit&) = delete;
  Credit& operator=(const Credit&) = delete;

  ~Credit() {
    link_->finish(bytes_, accepted_, delivered_.load(std::memory_order_acquire));
  }

  void accept() {
    link_->submitted();
    accepted_ = true;
  }

  void deliver() {
    delivered_.store(true, std::memory_order_release);
  }

private:
  const std::shared_ptr<Link> link_;
  const std::size_t bytes_;
  bool accepted_ = false;
  std::atomic<bool> delivered_{false};
};

/// Both command definitions hold the packet, including on a skipped
/// endpoint. Storage returns to the route only after both references drop.
struct Packet {
  Packet(const std::shared_ptr<Link>& link, std::size_t size)
      : credit(link, size)
      , bytes(size) {}

  void read(Arguments& args) {
    if (!bytes.empty()) {
      std::memcpy(bytes.data(), args.read(0), bytes.size());
    }
  }

  void write(Arguments& args) {
    if (!bytes.empty()) {
      std::memcpy(args.write(0), bytes.data(), bytes.size());
    }
    credit.deliver();
  }

  Credit credit;
  std::vector<std::uint8_t> bytes;
};

} // namespace

Permit::Permit(std::shared_ptr<Link> link, std::shared_ptr<Lease> source,
               std::shared_ptr<Lease> destination)
    : link(std::move(link))
    , source(std::move(source))
    , destination(std::move(destination)) {}

Exchange Permit::send(const Stream& from, Buffer input, const Stream& to, Buffer output,
                      const Waits& waits) {
  std::lock_guard<std::mutex> lock(mutex);
  require(!revoked, Code::access_denied, "peer permission revoked");
  require(source->context->owns(from) && destination->context->owns(to),
          Code::wrong_context, "incorrect peer stream");
  const auto size = input.size();
  std::vector<Use> reads;
  std::vector<Use> writes;
  if (size) {
    require(source->context->owns(input) && destination->context->owns(output),
            Code::wrong_context, "incorrect peer allocation");
    reads.push_back({std::move(input), Mode::read});
    writes.push_back({std::move(output), Mode::write});
  }
  auto packet = std::make_shared<Packet>(link, size);
  auto produce = Command::host(size ? "peer-read" : "peer-signal", std::move(reads),
                               [packet](Arguments& args) { packet->read(args); });
  auto consume = Command::host(size ? "peer-write" : "peer-wait", std::move(writes),
                               [packet](Arguments& args) { packet->write(args); });
  auto result = detail::relay({from, std::move(produce), waits.source},
                              {to, std::move(consume), waits.destination});
  packet->credit.accept();
  return {std::move(result.first), std::move(result.second)};
}

} // namespace aigpu::b2::partition::impl

namespace aigpu::b2::partition {

Peer::Peer(std::shared_ptr<impl::Permit> permit)
    : permit_(std::move(permit)) {}

impl::Permit& Peer::checked() const {
  detail::require(permit_ != nullptr, Code::invalid_handle, "empty peer permit");
  return *permit_;
}

Exchange Peer::copy(const Stream& from, Buffer input, const Stream& to, Buffer output,
                    const Waits& waits) const {
  detail::require(input.size() && input.size() == output.size(), Code::invalid_argument,
                  "peer copy requires matching nonempty buffers");
  return checked().send(from, std::move(input), to, std::move(output), waits);
}

Exchange Peer::fence(const Stream& from, const Stream& to, const Waits& waits) const {
  return checked().send(from, {}, to, {}, waits);
}

void Peer::revoke() const {
  auto& permit = checked();
  std::lock_guard<std::mutex> lock(permit.mutex);
  permit.revoked = true;
}

bool Peer::revoked() const {
  auto& permit = checked();
  std::lock_guard<std::mutex> lock(permit.mutex);
  return permit.revoked;
}

RouteStatus Peer::route() const {
  return checked().link->status();
}

} // namespace aigpu::b2::partition
