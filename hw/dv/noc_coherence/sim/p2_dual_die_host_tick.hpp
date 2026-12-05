// SPDX-License-Identifier: Apache-2.0
#ifndef P2_DUAL_DIE_HOST_TICK_HPP
#define P2_DUAL_DIE_HOST_TICK_HPP

#include <cstdint>
#include <type_traits>

namespace p2_ref::host_tick {

enum class Stage { Driven, Settled, Retired };

// Detached ordinal metadata only; no DUT reference or queue mutation surface.
struct Observation {
    Stage stage;
    std::uint64_t completed_rises;
};

struct NoActions {};
struct NoObserver {};

// Each operation belongs to the fixture. The actual two-die evaluation order
// is owned by eval_both. Lowering + two separate wire turns is shared here.
template<class Pack, class Clocks, class Cross, class Service, class Eval, class Retire>
struct Operations {
    Pack pack_pending;
    Clocks set_clocks;
    Cross cross_wire;
    Service service_settled;
    Eval eval_both;
    Retire retire_pops;
};

template<class... F> Operations(F...) -> Operations<F...>;

template<class Ops, class Actions = NoActions, class Observer = NoObserver>
constexpr void tick(Ops&& ops, std::uint64_t& ordinal,
                    Actions&& actions = {}, Observer&& observer = {}) {
    constexpr bool with_actions = !std::is_same_v<std::decay_t<Actions>, NoActions>;
    constexpr bool with_observer = !std::is_same_v<std::decay_t<Observer>, NoObserver>;
    if constexpr (with_observer) {
        static_assert(noexcept(observer(Observation{})), "host tick observer must be noexcept");
    }

    ops.pack_pending();
    if constexpr (with_actions) actions.drive();
    if constexpr (with_observer) observer(Observation{Stage::Driven, ordinal});

    ops.set_clocks(false);
    ops.cross_wire();
    ops.cross_wire();
    if constexpr (with_actions) actions.before_rise();
    if constexpr (with_observer) observer(Observation{Stage::Settled, ordinal});
    ops.service_settled();

    ops.set_clocks(true);
    ops.eval_both();
    const auto retired_ordinal = ++ordinal;
    ops.retire_pops();
    // A bound ordinary bridge owns this side effect, not the observer.
    // Errors propagate; the caller must not replay a partially applied tick.
    if constexpr (with_actions) actions.after_retire(retired_ordinal);
    if constexpr (with_observer) observer(Observation{Stage::Retired, retired_ordinal});
}

} // namespace p2_ref::host_tick

#endif
