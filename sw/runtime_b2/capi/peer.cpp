// SPDX-License-Identifier: Apache-2.0
#include "partition.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;
using namespace aigpu::b2::partition;

namespace {

template <typename Function>
aigpuResult exchange(aigpuPeer peer, const aigpuPeerWaits* waits, aigpuExchange* destination,
                     Function function) {
  return invoke([&] {
    auto& handles = output(destination);
    Output<Ticket> producer(&handles.producer);
    Output<Ticket> consumer(&handles.consumer);
    const auto permit = get<Peer>(peer);
    Waits local;
    if (waits) {
      local.source = tickets(waits->source_count, waits->source);
      local.destination = tickets(waits->destination_count, waits->destination);
    }
    auto result = function(*permit, local);
    producer.commit(std::move(result.producer));
    consumer.commit(std::move(result.consumer));
  });
}

} // namespace

aigpuResult aigpuFabricConnect(aigpuFabric fabric, aigpuSlice source, aigpuSlice destination,
                               aigpuPeer* peer) {
  return create<Peer>(peer, [&] {
    return get<Fabric>(fabric)->connect(*get<Slice>(source), *get<Slice>(destination));
  });
}

aigpuResult aigpuPeerCopy(aigpuPeer peer, aigpuStream from, aigpuBuffer source, aigpuStream to,
                          aigpuBuffer destination, const aigpuPeerWaits* waits, aigpuExchange* result) {
  return exchange(peer, waits, result, [&](const Peer& permit, const Waits& dependencies) {
    return permit.copy(*get<Stream>(from), *get<Buffer>(source),
                       *get<Stream>(to), *get<Buffer>(destination), dependencies);
  });
}

aigpuResult aigpuPeerFence(aigpuPeer peer, aigpuStream from, aigpuStream to,
                           const aigpuPeerWaits* waits, aigpuExchange* result) {
  return exchange(peer, waits, result, [&](const Peer& permit, const Waits& dependencies) {
    return permit.fence(*get<Stream>(from), *get<Stream>(to), dependencies);
  });
}

aigpuResult aigpuPeerRevoke(aigpuPeer peer) {
  return invoke([&] { get<Peer>(peer)->revoke(); });
}

aigpuResult aigpuPeerRevoked(aigpuPeer peer, uint32_t* revoked) {
  return invoke([&] { output(revoked) = get<Peer>(peer)->revoked(); });
}

aigpuResult aigpuPeerRoute(aigpuPeer peer, aigpuRouteStatus* status) {
  return invoke([&] { output(status) = route_status(get<Peer>(peer)->route()); });
}
