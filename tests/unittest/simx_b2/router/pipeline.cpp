// SPDX-License-Identifier: Apache-2.0
#include "check.h"
#include "b2/noc/protection.h"
#include "VBuf.h"
#include "VEscape.h"
#include "VRoute.h"
#include "VState.h"

namespace router_check {

namespace {

struct Source {
  size_t left = 0;
  Header header;

  Flit next(check::Random& random, Network channel) {
    if (!left) {
      header.network = channel;
      header.route = Route::xy;
      header.sequence = random.next() & 15;
      header.id = random.next();
      header.source = site.here();
      header.destination = geometry.point(random.next() % geometry.size());
      header.quality = static_cast<Quality>(random.next() & 3);
      header.multicast = channel != Network::escape && random.next() % 3 == 0;
      if (header.multicast) {
        header.route = Route::multicast;
        header.receivers = 1 + random.next() % 63;
      } else {
        header.receivers = 0;
      }
      left = random.next() % 9;
      header.form = left ? Form::head : Form::single;
    } else {
      --left;
      header.form = left ? Form::body : Form::tail;
      header.sequence = (header.sequence + 1) & 15;
    }
    return encode({header, random.bytes<Block>(), 0}).flit;
  }
};

class Pipeline {
public:
  Pipeline() {
    check::reset(buffer_);
    check::reset(route_);
    check::reset(state_);
    check::reset(escape_);
  }

  void edge(const Intake& model, const Contenders& current,
            const Arrivals& input, const Resolution& outcome) {
    auto& state = state_;
    auto& buffer = buffer_;
    auto& route = route_;
    auto& escape = escape_;
    wires::drive(buffer.in_flit, pack(input.packets[terminal]));
    buffer.deq_en = outcome.retirements(terminal);
    buffer.eval();
    REQUIRE(current.refunds[terminal] == buffer.in_credit_ret);
    state.vc_valid = buffer.vc_valid;
    state.head_flit = buffer.head_flit;
    state.head_is_head = buffer.head_is_head;
    state.head_is_tail = buffer.head_is_tail;
    state.vc_alloc_grant = mask(outcome.allocated[terminal]);
    state.vc_alloc_out_vc = 0;
    for (size_t i = 0; i < virtual_channels; ++i) {
      if (auto choice = outcome.allocated[terminal][i]) {
        state.vc_alloc_out_vc |= number(*choice) << (3 * i);
      }
    }
    state.esc_promote_en = escape.esc_promote_en >> (terminal * virtual_channels);
    state.out_vc_reserved = flags(outcome.reserved);
    state.sw_grant = mask(outcome.switched[terminal]);
    state.mcast_fork_done = mask(outcome.replicated[terminal]);
    state.flit_retired = buffer.deq_en;
    state.age_boost_thresh = input.policy.boost;
    state.eval();
    route.escape_en = input.escape;
    route.vc_valid = buffer.vc_valid;
    route.vc_need_route = state.vc_need_route;
    route.head_flit = buffer.head_flit;
    route.esc_promote_en = state.esc_promote_en;
    route.eval();
    state.route_info = route.route_info;
    state.route_valid = route.route_valid;
    state.eval();
    connect_watchdog(input, outcome);
    compare(model, current);
    REQUIRE(mask(model.releases(current, outcome)[terminal]) == state.vc_tail_release);
    check::edge(buffer);
    check::edge(route);
    check::edge(state);
    check::edge(escape);
  }

private:
  void connect_watchdog(const Arrivals& input, const Resolution& outcome) {
    auto& escape = escape_;
    escape.escape_en = input.escape;
    escape.starvation_limit = input.policy.starvation;
    constexpr auto first = terminal * virtual_channels;
    escape.vc_valid = state_.vc_valid << first;
    escape.vc_busy = state_.vc_busy << first;
    escape.vc_in_escape = state_.vc_in_escape << first;
    escape.vc_is_mcast = state_.vc_is_mcast << first;
    Fields<300> ages;
    ages.put(first * 12, virtual_channels * 12, state_.vc_wait_age);
    wires::drive(escape.vc_wait_age, ages);
    escape.esc_credit_avail = 31;
    escape.esc_vc_reserved = 0;
    for (size_t p = 0; p < directions; ++p) {
      escape.esc_vc_reserved |= outcome.reserved[p][number(Network::escape)] << p;
    }
    escape.eval();
  }

  void compare(const Intake& model, const Contenders& current) const {
    auto& requests = current.requests[terminal];
    auto& alarm = model.alarm();
    REQUIRE(alarm.alert == escape_.starvation_alert);
    REQUIRE(alarm.age == escape_.max_wait_age_out);
    REQUIRE(alarm.promotions == escape_.esc_promotions_out);
    REQUIRE(alarm.occupied == escape_.esc_active_cycles_out);
    REQUIRE(model.routes(Direction::local).paths == route_.routes_computed_out);
    REQUIRE(mask(current.heads[terminal]) == buffer_.vc_valid);
    for (size_t v = 0; v < virtual_channels; ++v) {
      auto& q = requests[v];
      auto& stats = model.circuit(Direction::local, static_cast<Network>(v)).counters();
      verify(buffer_.head_flit, v, current.heads[terminal][v]);
      REQUIRE(q.valid == field(buffer_.vc_valid, v));
      REQUIRE(q.busy() == field(state_.vc_busy, v));
      REQUIRE(q.route == field(state_.vc_need_route, v));
      REQUIRE(q.allocate == field(state_.vc_need_vca, v));
      REQUIRE(q.select == field(state_.vc_need_swa, v));
      REQUIRE(q.multicast == field(state_.vc_is_mcast, v));
      REQUIRE(q.escape == field(state_.vc_in_escape, v));
      REQUIRE(q.fault == field(state_.vc_pkt_atomicity_err, v));
      REQUIRE(q.age == field(state_.vc_wait_age, v, 12));
      REQUIRE(number(q.output) == field(state_.assigned_out_port, v, 3));
      REQUIRE(number(q.channel) == field(state_.assigned_out_vc, v, 3));
      REQUIRE(q.ports == field(state_.assigned_mcast_pmask, v, 5));
      REQUIRE(unsigned(q.state) == field(state_.vc_fsm_state_dbg, v, 3));
      REQUIRE(unsigned(q.quality) == field(state_.effective_qos, v, 2));
      REQUIRE(stats.active == state_.vc_active_cycles_out[v]);
      REQUIRE(stats.stalled == state_.vc_stall_cycles_out[v]);
      REQUIRE(stats.waiting == state_.vc_wait_vca_cycles_out[v]);
      REQUIRE(stats.forwarded == state_.vc_pkts_forwarded_out[v]);
    }
  }

  VBuf buffer_;
  VRoute route_;
  VState state_;
  VEscape escape_;
};

void pipeline() {
  check::Random random(95911);
  Pipeline rtl;
  Intake model(site);
  Channels<Source> generators;
  size_t forwards = 0;
  size_t expected = 0;
  size_t blocking = 0;
  size_t forks = 0;
  constexpr uint64_t traffic = 17000;
  for (check::cycle = 0; check::cycle < traffic + 512; ++check::cycle) {
    bool drain = check::cycle >= traffic;
    Arrivals input;
    input.policy.starvation = 1 + random.next() % 7;
    input.policy.boost = random.next() % 10;
    auto current = model.signals(input.policy.boost);
    auto start = model.ingress(Direction::local).signals();
    Resolution outcome;
    for (auto& port : outcome.reserved) {
      for (auto& item : port) {
        item = !drain && random.next() % 4 == 0;
      }
    }
    for (size_t v = 0; v < virtual_channels; ++v) {
      auto& request = current.requests[terminal][v];
      if (request.allocate && (drain || random.next() % 8 == 0)) {
        outcome.allocated[terminal][v] = request.channel;
      }
      if (request.select && (drain || wires::coin(random))) {
        outcome.switched[terminal][v] = true;
      }
      if (request.state == State::fork && request.valid && (drain || wires::coin(random))) {
        outcome.replicated[terminal][v] = true;
        ++forks;
      }
      blocking += request.multicast && request.state == State::waiting;
    }
    size_t lane = drain ? check::cycle % virtual_channels : random.next() % virtual_channels;
    bool room = start.status[lane].free || outcome.grant(terminal, lane).retired;
    if (room && (!drain || generators[lane].left)) {
      auto flit = generators[lane].next(random, static_cast<Network>(lane));
      input.packets[terminal] = flit;
      expected += flit.header.starts();
    }
    rtl.edge(model, current, input, outcome);
    model.advance(input, outcome);
    REQUIRE(!model.fault());
  }
  REQUIRE(!model.busy());
  REQUIRE(forks > 150);
  REQUIRE(blocking > 50);
  for (size_t v = 0; v < virtual_channels; ++v) {
    auto& circuit = model.circuit(Direction::local, static_cast<Network>(v));
    forwards += circuit.counters().forwarded;
  }
  REQUIRE(forwards == expected);
  REQUIRE(model.alarm().promotions > 100);
  std::cout << "Input pipeline matched " << check::cycle << " edges and " << forwards
            << " packet completions with " << model.alarm().promotions << " promotions\n";
}

} // namespace
} // namespace router_check

int main() {
  return check::run("Router ingress RTL", [] {
    router_check::inputs();
    router_check::feedback();
    router_check::pipeline();
  });
}
