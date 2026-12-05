// SPDX-License-Identifier: Apache-2.0
#ifndef P2_ORDINARY_HOST_TICK_HPP
#define P2_ORDINARY_HOST_TICK_HPP

#include "p2_dual_die_host_tick.hpp"
#include <utility>

namespace p2_ref::ordinary_host {

// The bridge, not telemetry, owns accepted-grant installation and stores.
// The shared host ordinal is intentionally not passed as a measured bridge edge.
template<class Bridge, class Dies, class Harness, class RequestCount, class PendingCount>
struct BridgeActions {
    Bridge& bridge;
    const Dies& dies;
    Harness& harness;
    RequestCount requests;
    PendingCount pending;

    constexpr void drive() { bridge.drive(dies, requests()); }
    constexpr void before_rise() { bridge.before_rise(dies, pending()); }
    constexpr void after_retire(std::uint64_t) { bridge.after_rise(dies, harness); }
};

template<class Bridge, class Dies, class Harness, class RequestCount, class PendingCount>
BridgeActions(Bridge&, const Dies&, Harness&, RequestCount, PendingCount)
    -> BridgeActions<Bridge, Dies, Harness, RequestCount, PendingCount>;

// A null bridge is used only in the existing unbound training path. Once
// bound, all three actions run regardless of whether an observer is present.
template<class Ops, class Bridge, class Dies, class Harness, class RequestCount,
         class PendingCount, class Observer = host_tick::NoObserver>
constexpr void run_tick(Ops&& ops, std::uint64_t& ordinal, Bridge* bridge,
                        const Dies& dies, Harness& harness, RequestCount requests,
                        PendingCount pending, Observer&& observer = {}) {
    if (!bridge) {
        host_tick::tick(std::forward<Ops>(ops), ordinal, host_tick::NoActions{},
                        std::forward<Observer>(observer));
        return;
    }
    host_tick::tick(std::forward<Ops>(ops), ordinal,
                    BridgeActions{*bridge, dies, harness, requests, pending},
                    std::forward<Observer>(observer));
}

} // namespace p2_ref::ordinary_host

#endif
