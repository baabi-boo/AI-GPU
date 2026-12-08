// SPDX-License-Identifier: Apache-2.0
//
// This is a unit test of the actual P128 upper owner. The endpoints, pair,
// lender, P127 payment and ordinary-path quiet are driven at its public
// boundary. No stock path, backing RAM, or physical memory runs here.
#include "VVX_dxa_failed_pair_receipt_detach_owner.h"
#include "verilated.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {

using Word = std::uint32_t;
using Scope = std::array<Word, 9>;
using Pair = std::array<Word, 8>;
using Tags = std::array<Word, 4>;
using Lenders = std::array<Word, 3>;

constexpr unsigned kApplied = 0;
constexpr unsigned kBadCommand = 1;
constexpr unsigned kUnsafe = 2;
constexpr unsigned kOld = 7;
constexpr Word kSelectedRoles = 5;

template <typename Bus, std::size_t N>
void put(Bus& bus, const std::array<Word, N>& words) {
    for (std::size_t i = 0; i < N; ++i)
        bus[i] = words[i];
}
template <typename Bus, std::size_t N>
bool equal_to(const Bus& bus, const std::array<Word, N>& words) {
    for (std::size_t i = 0; i < N; ++i)
        if (bus[i] != words[i])
            return false;
    return true;
}

template <std::size_t N>
constexpr void field(std::array<Word, N>& words, unsigned lsb,
                     unsigned width, Word value) {
    for (unsigned bit = 0; bit < width; ++bit) {
        if ((value >> bit) & Word{1})
            words[(lsb + bit) / 32] |= Word{1} << ((lsb + bit) % 32);
    }
}

struct Identity {
    unsigned slot;
    Word source_epoch, group, sbase, send, seq0, seq2, mbase, mend;

    constexpr Scope outer() const {
        return {mend, mbase, seq0, seq2, send, sbase, group, source_epoch, Word(slot)};
    }

    constexpr Pair pair() const {
        Pair out{};
        field(out, 0, 32, mend);
        field(out, 32, 32, mbase);
        field(out, 64, 32, send);
        field(out, 96, 32, sbase);
        field(out, 128, 3, kSelectedRoles);
        field(out, 131, 32, seq0);
        field(out, 163, 32, seq2);
        field(out, 195, 32, group);
        return out;
    }

    constexpr Lenders lenders() const {
        Lenders out{};
        field(out, 0, 2, 3);                // both original bulk Bs paid
        field(out, 2, 4, 15);               // two writes paid per original slot
        field(out, 6, 2, Word{1} << slot);  // only selected in failed custody
        field(out, 8, 2, 0);                // neither holds an ordinary loan
        field(out, 10, 2, Word{1} << (slot ^ 1u)); // peer remains prepared
        field(out, 12, 32, 0x10);           // per-slot source epochs
        field(out, 44, 32, 0x20);
        field(out, 76, 2, 3);               // both original lender leases live
        return out;
    }
};

constexpr Identity kB{1, 0x20, 0x81a00100, 0x3080, 0x3100,
                      0x41010081, 0x91bc00a1, 0x3200, 0x3280};
constexpr Identity kA{0, 0x10, 0xb7d00101, 0x3000, 0x3080,
                      0xa0431090, 0x287b01b2, 0x3180, 0x3200};
constexpr Tags kTags{0xe771ff11, 0x5199919a, 0xe3270af8, 0xa9f1ce83};
// These static checks exercise field splits despite testing ordinary legal windows.
static_assert(kB.outer()[8] == 1 && kA.outer()[8] == 0);
static_assert(kB.pair()[0] == kB.mend && kB.pair()[1] == kB.mbase);
static_assert(kB.pair()[2] == kB.send && kB.pair()[3] == kB.sbase);
static_assert((kB.pair()[4] & 7u) == 5u && kB.pair()[7] == (kB.group >> 29));
static_assert(kB.lenders()[0] == 0x104bf && kB.lenders()[1] == 0x20000 &&
              kB.lenders()[2] == 0x3000);

struct Command {
    Word tag;
    Tags tags;
    Scope scope;
};

struct Counts {
    unsigned cases = 0, checks = 0, cycles = 0;
    unsigned prior_pulses = 0, prior_applied_pulses = 0;
    unsigned command_edges = 0, pair_edges = 0, ack_edges = 0;
    unsigned result_applied = 0, result_bad = 0, result_unsafe = 0;
    unsigned held_result_cycles = 0;

    void add(const Counts& x) {
        cases += x.cases;
        checks += x.checks;
        cycles += x.cycles;
        prior_pulses += x.prior_pulses;
        prior_applied_pulses += x.prior_applied_pulses;
        command_edges += x.command_edges;
        pair_edges += x.pair_edges;
        ack_edges += x.ack_edges;
        result_applied += x.result_applied;
        result_bad += x.result_bad;
        result_unsafe += x.result_unsafe;
        held_result_cycles += x.held_result_cycles;
    }
};

struct Test {
    const Identity id;
    const std::string_view name;
    VerilatedContext context;
    VVX_dxa_failed_pair_receipt_detach_owner d{&context};
    Counts n{};

    // The DUT receives only actual payment; an offered predecessor report
    // is deliberately modeled separately from its acceptance by software.
    bool prior_offer = false;
    bool prior_ready = false;

    Test(std::string_view label, const Identity& identity)
        : id(identity), name(label) {
        n.cases = 1;
        d.clk = 0;
        d.reset = 1;
        d.prior_paid = 0;
        d.prior_status = kApplied;
        d.prior_before_live = 1;
        d.prior_after_failed = 1;
        put(d.prior_tags, kTags);
        put(d.prior_scope, id.outer());
        put(d.actual_scope, id.outer());
        put(d.actual_lenders, id.lenders());
        d.endpoint_tombstones = 3;
        d.host_paid = 1;
        d.inner_response_pending = 0;
        d.native_and_members_withdrawn = 1;
        d.source_collected = 1;
        d.route_and_group_retained = 1;
        d.collector_mask = kOld;
        d.collector_detached = 0;
        d.current_safe = 1;
        d.hard_fault = 0;
        d.cmd_valid = 0;
        write_command(command());
        d.pair_ready = 0;
        d.ack_valid = 0;
        write_ack(id.pair(), kOld, 0, kApplied);
        d.result_ready = 0;
        eval();
        tick();
        d.reset = 0;
        eval();
        closed();
        check(!d.busy && !d.fault && !d.stopped, "cold idle is not backpressured cleanly");
    }

    ~Test() { d.final(); }

    void check(bool ok, std::string_view why) {
        ++n.checks;
        if (!ok)
            throw std::runtime_error(std::string(name) + " cycle " +
                                     std::to_string(n.cycles) + ": " + std::string(why));
    }

    void eval() {
        d.clk = 0;
        d.prior_paid = prior_offer && prior_ready;
        d.eval();
    }

    void tick() {
        eval();
        if (!d.reset) {
            if (d.prior_paid) {
                ++n.prior_pulses;
                if (d.prior_status == kApplied)
                    ++n.prior_applied_pulses;
            }
            if (d.cmd_valid && d.cmd_ready)
                ++n.command_edges;
            if (d.pair_apply) {
                check(d.pair_ready && !d.ack_valid && !d.result_valid,
                      "lower pulse is not an exclusive real accepted application");
                ++n.pair_edges;
            }
            if (d.ack_valid && d.ack_ready) {
                check(!d.pair_apply && !d.result_valid,
                      "ACK was spent together with an apply or result");
                ++n.ack_edges;
            }
            if (d.result_valid) {
                if (!d.result_ready) {
                    ++n.held_result_cycles;
                } else if (d.result_status == kApplied) {
                    ++n.result_applied;
                } else if (d.result_status == kBadCommand) {
                    ++n.result_bad;
                } else {
                    check(d.result_status == kUnsafe, "unrecognized paid result status");
                    ++n.result_unsafe;
                }
            }
        }
        d.clk = 1;
        d.eval();
        ++n.cycles;
        eval();
    }

    Command command() const {
        return {Word{0xfea598d1} ^ Word(id.slot), kTags, id.outer()};
    }
    void write_command(const Command& c) {
        d.cmd_tag = c.tag;
        put(d.cmd_prior_tags, c.tags);
        put(d.cmd_scope, c.scope);
    }
    void write_ack(const Pair& identity, unsigned before, unsigned after, unsigned status) {
        put(d.ack_pair_scope, identity);
        d.ack_before_mask = before;
        d.ack_after_mask = after;
        d.ack_status = status;
    }
    void offer_ack(const Pair& identity, unsigned before = kOld,
                   unsigned after = 0, unsigned status = kApplied) {
        check(!d.ack_valid, "test attempted to replace a stalled lower offer");
        write_ack(identity, before, after, status);
        d.ack_valid = 1;
        eval();
    }

    void no_lower() {
        check(!d.pair_apply && !d.ack_ready && !d.result_valid, "unexpected apply/ACK/report offer");
    }
    void closed() {
        no_lower();
        check(!d.cmd_ready, "fresh command is not owned");
    }
    void stop_cleanly(bool sticky) {
        closed();
        check(d.stopped && !d.busy && bool(d.fault) == sticky, "wrong terminal refusal/integrity indication");
    }
    void in_offer() {
        closed();
        check(d.busy && !d.stopped && !d.fault, "owed lower operation not held without READY");
        check(equal_to(d.pair_scope, id.pair()), "held lower identity changed");
    }

    void book(bool hold_report = false) {
        check(!prior_offer && !prior_ready, "test reused outstanding predecessor channels");
        d.prior_status = kApplied;
        d.prior_before_live = 1;
        d.prior_after_failed = 1;
        put(d.prior_tags, kTags);
        put(d.prior_scope, id.outer());
        prior_offer = true;
        prior_ready = false;
        eval();
        if (hold_report) {
            for (unsigned i = 0; i < 5; ++i) {
                closed();
                check(!d.busy && !d.fault && !d.stopped, "held predecessor synthesized owner age");
                tick();
            }
        }
        prior_ready = true;
        eval();
        closed(); // A command cannot be spent on the prior payment edge.
        const unsigned prior = n.prior_pulses;
        const unsigned commands = n.command_edges;
        tick();
        prior_offer = prior_ready = false;
        d.prior_before_live = 0;
        d.prior_after_failed = 0;
        put(d.prior_tags, Tags{});
        put(d.prior_scope, Scope{});
        // As on the real path, these old outputs cease being meaningful
        // after transfer; future checks must use the actually booked copy.
        eval();
        no_lower();
        check(n.prior_pulses == prior + 1 && n.command_edges == commands,
              "old report booking was not its own edge");
        check(d.cmd_ready && d.busy && !d.fault && !d.stopped,
              "authentic old payment did not authorize a later command");
    }

    void pay_command(const Command& c) {
        if (d.cmd_valid) {
            check(d.cmd_tag == c.tag && equal_to(d.cmd_scope, c.scope) &&
                  equal_to(d.cmd_prior_tags, c.tags), "test altered a held command");
        } else {
            write_command(c);
            d.cmd_valid = 1;
        }
        eval();
        check(d.cmd_ready && !d.pair_apply && !d.ack_ready && !d.result_valid,
              "command cannot share the lower application or a result edge");
        const unsigned accepted = n.command_edges;
        tick();
        d.cmd_valid = 0;
        eval();
        check(n.command_edges == accepted + 1 && !d.cmd_ready, "wrong command acceptance count");
    }

    void apply() {
        const unsigned applications = n.pair_edges;
        d.pair_ready = 1;
        eval();
        check(d.pair_apply && !d.ack_ready && !d.result_valid && !d.cmd_ready,
              "healthy lower READY did not produce the sole exact apply");
        check(equal_to(d.pair_scope, id.pair()), "apply did not carry full booked group/key/windows");
        check(d.collector_mask == kOld && !d.collector_detached,
              "test failed to supply actual pre-apply positive evidence");
        tick();
        closed();
        check(n.pair_edges == applications + 1 && d.busy && !d.fault && !d.stopped,
              "after apply missing distinct observe step or repeated legal take");
    }

    void observed() {
        d.collector_mask = 0;
        d.collector_detached = 1;
        eval();
        closed();
        tick();
        closed();
        check(d.busy && !d.fault && !d.stopped,
              "new raw state did not remain open for later independent ACK");
    }

    void expect_result(const Command& c, unsigned status) {
        check(d.result_valid && d.busy && !d.cmd_ready && !d.pair_apply && !d.ack_ready,
              "missing or conflicting owned result offer");
        check(d.result_status == status && d.result_tag == c.tag,
              "result changed original command tag or typed status");
        check(equal_to(d.result_prior_tags, c.tags) && equal_to(d.result_scope, c.scope),
              "result changed original four lineage tags or full scope");
        check(d.result_before_mask == (status == kApplied ? kOld : 0) &&
              d.result_after_mask == 0, "result misrepresented the actual mask transition");
    }

    void ack_success(const Command& c) {
        offer_ack(id.pair());
        check(d.ack_ready && !d.result_valid && !d.pair_apply,
              "exact later lower receipt could not pay");
        const unsigned paid = n.ack_edges;
        tick();
        d.ack_valid = 0;
        eval();
        check(n.ack_edges == paid + 1, "registered result missed its distinct exact ACK credit");
        expect_result(c, kApplied);
    }

    void consume(const Command& c, unsigned status, unsigned hold) {
        for (unsigned i = 0; i < hold; ++i) {
            expect_result(c, status);
            tick();
        }
        expect_result(c, status);
        const unsigned paid = n.result_applied + n.result_bad + n.result_unsafe;
        d.result_ready = 1;
        tick();
        closed();
        check(n.result_applied + n.result_bad + n.result_unsafe == paid + 1 &&
              !d.busy && !d.stopped, "result READY did not pay exactly one old held result");
    }
};

template <typename Body>
void run(Counts& sums, std::string_view label, const Identity& id, Body body) {
    Test t(label, id);
    body(t);
    sums.add(t.n);
}

void ready_for_apply(Test& t) {
    t.book();
    t.pay_command(t.command());
    t.in_offer();
}

void ready_for_ack(Test& t) {
    ready_for_apply(t);
    t.apply();
    t.observed();
}

void positive(Counts& n) {
    for (const auto id : {kA, kB}) {
        run(n, id.slot ? "B, held edges" : "A, immediate lower READY", id, [](Test& t) {
            const auto c = t.command();
            t.d.cmd_valid = 1; // a legal immutable command before earlier credit
            t.d.pair_ready = 1;
            t.d.current_safe = 0; // not fabricated permission; booking and issue differ
            t.book(true);
            t.d.current_safe = 1;
            if (t.id.slot)
                t.d.pair_ready = 0;
            t.pay_command(c);
            if (t.id.slot)
                for (unsigned i = 0; i < 4; ++i) {
                    t.in_offer();
                    t.tick();
                }
            t.apply();
            // A booked write is not observed as done while the interface
            // still shows the exact older paid raw validity.
            for (unsigned i = 0; i < 3; ++i) {
                t.closed();
                t.check(t.d.busy && !t.d.stopped, "normal write observation wait was lost");
                t.tick();
            }
            t.observed();
            t.ack_success(c);
            t.consume(c, kApplied, t.id.slot ? 8 : 3);
            // Owning nothing fresh does not allow a replay with new or old tags.
            t.d.cmd_valid = 1;
            t.d.pair_ready = 1;
            for (unsigned i = 0; i < 3; ++i) {
                t.closed();
                t.tick();
            }
            t.check(t.n.prior_pulses == 1 && t.n.command_edges == 1 && t.n.pair_edges == 1 &&
                    t.n.ack_edges == 1 && t.n.result_applied == 1,
                    "positive did not traverse all five distinct true boundaries once");
        });
    }
}

void denied_prior_status(Counts& n) {
    for (const unsigned status : {1u, 2u, 3u}) {
        run(n, "otherwise-identical non-APPLIED prior status", kB, [status](Test& t) {
            t.d.cmd_valid = 1;
            t.d.pair_ready = 1;
            t.d.prior_status = status;
            t.prior_offer = t.prior_ready = true;
            t.eval();
            t.closed();
            t.tick();
            t.prior_offer = t.prior_ready = false;
            for (unsigned i = 0; i < 5; ++i) {
                t.eval();
                t.closed();
                t.check(!t.d.busy && !t.d.stopped && !t.d.fault,
                        "paid non-APPLIED status was booked or disrupted clean wait");
                t.tick();
            }
            t.check(t.n.prior_pulses == 1 && t.n.prior_applied_pulses == 0 &&
                    t.n.command_edges == 0 && t.n.pair_edges == 0,
                    "denial past accepted predecessor did not stay inert");
            t.book();
            t.pay_command(t.command());
            t.apply();
            t.observed();
            t.ack_success(t.command());
            t.consume(t.command(), kApplied, 2);
            t.check(t.n.prior_pulses == 2 && t.n.prior_applied_pulses == 1 &&
                    t.n.command_edges == 1 && t.n.pair_edges == 1 && t.n.ack_edges == 1,
                    "only the later genuine APPLIED may book recovery");
        });
    }
}

struct ScopeFlip {
    std::string_view name;
    unsigned word;
    Word xor_mask;
};
constexpr std::array<ScopeFlip, 9> kScopeFlips{{
    {"metadata limit", 0, 0x80}, {"metadata base", 1, 0x80},
    {"role0 member sequence", 2, 0x10000}, {"role2 member sequence", 3, 0x80000000},
    {"source limit", 4, 0x80}, {"source base", 5, 0x80},
    {"group epoch high bit", 6, 0x80000000}, {"source epoch", 7, 0x100}, {"selected slot", 8, 1}
}};

void refuse_bad_prior(Test& t) {
    t.d.cmd_valid = 1;
    t.d.pair_ready = 1;
    t.prior_offer = t.prior_ready = true;
    t.eval();
    t.closed();
    t.tick();
    t.prior_offer = t.prior_ready = false;
    t.eval();
    t.stop_cleanly(true);
    t.tick();
    t.stop_cleanly(true);
    t.check(t.n.prior_applied_pulses == 1 && t.n.command_edges == 0 &&
            t.n.pair_edges == 0 && t.n.ack_edges == 0,
            "bad accepted predecessor spent a separate transaction");
}

void prior_mismatch(Counts& n) {
    for (const auto change : kScopeFlips) {
        run(n, change.name, kB, [change](Test& t) {
            auto different = t.id.outer();
            different[change.word] ^= change.xor_mask;
            put(t.d.prior_scope, different);
            refuse_bad_prior(t);
        });
    }
    for (const bool before_missing : {true, false}) {
        run(n, before_missing ? "before-live witness missing" : "after-failed witness missing",
            kA, [before_missing](Test& t) {
                t.d.prior_before_live = !before_missing;
                t.d.prior_after_failed = before_missing;
                refuse_bad_prior(t);
            });
    }
}

enum class Fence {
    HostUnpaid, PairPending, ProducerLive, SourceNotCollected, RouteOrBinderLost,
    Role0NotAborted, Role2NotAborted, BothNotAborted, PartialCapture, OldClaimDetached
};
constexpr std::array kFences{
    Fence::HostUnpaid, Fence::PairPending, Fence::ProducerLive, Fence::SourceNotCollected,
    Fence::RouteOrBinderLost, Fence::Role0NotAborted, Fence::Role2NotAborted,
    Fence::BothNotAborted, Fence::PartialCapture, Fence::OldClaimDetached
};

std::string_view fence_name(Fence f) {
    switch (f) {
    case Fence::HostUnpaid: return "P66 host not paid";
    case Fence::PairPending: return "internal pair still owes its response";
    case Fence::ProducerLive: return "native or member terminal still offered";
    case Fence::SourceNotCollected: return "P41 or P62 owns live producer state";
    case Fence::RouteOrBinderLost: return "route/binder/group no longer retained";
    case Fence::Role0NotAborted: return "real role0 tombstone missing";
    case Fence::Role2NotAborted: return "real role2 tombstone missing";
    case Fence::BothNotAborted: return "both real tombstones missing";
    case Fence::PartialCapture: return "partial old capture mask";
    case Fence::OldClaimDetached: return "forged detached claim on old mask";
    }
    throw std::logic_error("unknown modeled fence");
}

void break_fence(Test& t, Fence f) {
    switch (f) {
    case Fence::HostUnpaid: t.d.host_paid = 0; break;
    case Fence::PairPending: t.d.inner_response_pending = 1; break;
    case Fence::ProducerLive: t.d.native_and_members_withdrawn = 0; break;
    case Fence::SourceNotCollected: t.d.source_collected = 0; break;
    case Fence::RouteOrBinderLost: t.d.route_and_group_retained = 0; break;
    case Fence::Role0NotAborted: t.d.endpoint_tombstones = 2; break;
    case Fence::Role2NotAborted: t.d.endpoint_tombstones = 1; break;
    case Fence::BothNotAborted: t.d.endpoint_tombstones = 0; break;
    case Fence::PartialCapture: t.d.collector_mask = 6; break;
    case Fence::OldClaimDetached: t.d.collector_detached = 1; break;
    }
}

void debt_fences(Counts& n) {
    for (const auto f : kFences) {
        run(n, std::string(fence_name(f)) + " on prior credit", kB, [f](Test& t) {
            break_fence(t, f);
            refuse_bad_prior(t);
        });
        run(n, std::string(fence_name(f)) + " after command", kA, [f](Test& t) {
            ready_for_apply(t);
            break_fence(t, f);
            t.d.pair_ready = 1; // downstream wants it; independently broken safety wins
            t.eval();
            t.closed();
            t.tick();
            t.expect_result(t.command(), kUnsafe);
            t.check(t.d.fault, "scope/debt loss did not give sticky independent integrity diagnosis");
            t.consume(t.command(), kUnsafe, 2);
            t.check(t.n.pair_edges == 0 && t.n.ack_edges == 0, "a late busy claimant spent actual apply/debt");
        });
        if (f != Fence::OldClaimDetached) {
            run(n, std::string(fence_name(f)) + " after sampled mask clear", kB, [f](Test& t) {
                ready_for_ack(t);
                break_fence(t, f);
                t.offer_ack(t.id.pair());
                t.closed();
                t.tick();
                t.stop_cleanly(true);
                t.check(t.n.pair_edges == 1 && t.n.ack_edges == 0 &&
                        t.n.result_applied == 0, "independent lost debt fence became a success");
            });
        }
    }
}

void refuse_bad_command(Test& t, const Command& wrong) {
    t.book();
    t.d.pair_ready = 1;
    t.pay_command(wrong);
    t.expect_result(wrong, kBadCommand);
    t.check(!t.d.fault, "typed wrong admin identity mislabeled as raw corruption");
    t.consume(wrong, kBadCommand, 2);
    t.check(t.n.command_edges == 1 && t.n.pair_edges == 0 && t.n.ack_edges == 0 &&
            t.n.result_bad == 1 && t.n.result_applied == 0,
            "wrong administration was coerced into a lower ownership change");
}

void wrong_command(Counts& n) {
    for (const auto change : kScopeFlips) {
        run(n, change.name, kB, [change](Test& t) {
            auto wrong = t.command();
            wrong.scope[change.word] ^= change.xor_mask;
            refuse_bad_command(t, wrong);
        });
    }
    constexpr std::array<std::string_view, 4> tags{
        "prior maintenance tag", "prior lender tag", "prior binder tag", "prior route tag"
    };
    for (unsigned i = 0; i < tags.size(); ++i) {
        run(n, tags[i], kA, [i](Test& t) {
            auto wrong = t.command();
            wrong.tags[i] ^= 0x80004000u;
            refuse_bad_command(t, wrong);
        });
    }
}

void refuse_active_ack(Test& t) {
    t.closed();
    t.tick();
    t.stop_cleanly(true);
    // Keep the exact original bad head held. Becoming otherwise live
    // later must not retrospectively spend that ACK or fabricate a result.
    t.d.collector_mask = 0;
    t.d.collector_detached = 1;
    t.eval();
    for (unsigned i = 0; i < 3; ++i) {
        t.stop_cleanly(true);
        t.tick();
    }
    t.check(t.d.ack_valid && t.n.ack_edges == 0 && t.n.result_applied == 0,
            "an unowned prior offered ACK was upgraded");
}

void early_ack(Counts& n) {
    run(n, "unsolicited exact-looking ACK", kB, [](Test& t) {
        t.offer_ack(t.id.pair());
        refuse_active_ack(t);
    });
    run(n, "ACK and genuine prior pulse together", kA, [](Test& t) {
        t.d.cmd_valid = 1;
        t.d.pair_ready = 1;
        t.prior_offer = t.prior_ready = true;
        t.offer_ack(t.id.pair());
        t.closed();
        t.tick();
        t.prior_offer = t.prior_ready = false;
        t.eval();
        t.stop_cleanly(true);
        t.check(t.n.prior_applied_pulses == 1 && t.n.command_edges == 0 &&
                t.n.pair_edges == 0 && t.n.ack_edges == 0,
                "foreign lower ACK shared/spent prior booking");
    });
    run(n, "command and counterfeit ACK same edge", kB, [](Test& t) {
        t.book();
        t.d.cmd_valid = 1;
        t.d.pair_ready = 1;
        t.offer_ack(t.id.pair());
        refuse_active_ack(t);
        t.check(t.n.command_edges == 0, "ack poison arrived too late to stop fresh command");
    });
    run(n, "lower READY and early ACK before application", kA, [](Test& t) {
        ready_for_apply(t);
        t.d.pair_ready = 1;
        t.offer_ack(t.id.pair());
        t.closed();
        t.tick();
        t.expect_result(t.command(), kUnsafe);
        t.check(t.d.fault && t.n.pair_edges == 0 && t.n.ack_edges == 0,
                "new apply was used to satisfy already-visible bad head");
        t.consume(t.command(), kUnsafe, 2);
    });
    run(n, "matching ACK while capture really remains 111", kB, [](Test& t) {
        ready_for_apply(t);
        t.apply();
        t.offer_ack(t.id.pair());
        refuse_active_ack(t);
        t.check(t.n.pair_edges == 1, "required actual earlier apply was missing");
    });
    run(n, "matching ACK on first raw 000 plus detached edge", kA, [](Test& t) {
        ready_for_apply(t);
        t.apply();
        t.d.collector_mask = 0;
        t.d.collector_detached = 1;
        t.offer_ack(t.id.pair());
        refuse_active_ack(t);
        t.check(t.n.pair_edges == 1, "required earlier apply was missing");
    });
}

struct PairBit {
    std::string_view name;
    unsigned bit_index;
};
constexpr std::array<PairBit, 8> kPairBits{{
    {"lower metadata limit", 7}, {"lower metadata base", 39},
    {"lower source limit", 71}, {"lower source base", 103}, {"lower sparse physical role mask", 129},
    {"lower full-width role0 sequence", 161}, {"lower full-width role2 sequence", 194},
    {"lower full-width group epoch", 226}
}};

void wrong_ack(Counts& n) {
    for (const auto bad : kPairBits) {
        run(n, bad.name, kB, [bad](Test& t) {
            ready_for_ack(t);
            auto different = t.id.pair();
            different[bad.bit_index / 32] ^= Word{1} << (bad.bit_index % 32);
            t.offer_ack(different);
            refuse_active_ack(t);
        });
    }
    for (unsigned before = 0; before < kOld; ++before) {
        run(n, "forged lower original mask", kA, [before](Test& t) {
            ready_for_ack(t);
            t.offer_ack(t.id.pair(), before, 0);
            refuse_active_ack(t);
        });
    }
    for (unsigned after = 1; after <= kOld; ++after) {
        run(n, "forged lower cleared mask", kB, [after](Test& t) {
            ready_for_ack(t);
            t.offer_ack(t.id.pair(), kOld, after);
            refuse_active_ack(t);
        });
    }
    for (const unsigned status : {1u, 2u, 3u}) {
        run(n, "non-APPLIED lower ACK with exact tuple", kA, [status](Test& t) {
            ready_for_ack(t);
            t.offer_ack(t.id.pair(), kOld, 0, status);
            refuse_active_ack(t);
        });
    }
    constexpr std::array<std::array<unsigned, 2>, 4> raw_cases{{{0, 0}, {7, 1}, {3, 0}, {3, 1}}};
    for (const auto raw : raw_cases) {
        run(n, "forged raw mask versus detached witness", kA, [raw](Test& t) {
            ready_for_apply(t);
            t.apply();
            t.d.collector_mask = raw[0];
            t.d.collector_detached = raw[1];
            t.offer_ack(t.id.pair());
            refuse_active_ack(t);
        });
    }
}

void late_unsafe(Counts& n) {
    for (const bool hard : {false, true}) {
        run(n, hard ? "independent hard fault before command" : "quiet authorization lost before command",
            kA, [hard](Test& t) {
                t.book();
                t.d.pair_ready = 1;
                if (hard) {
                    t.d.cmd_valid = 1;
                    t.d.hard_fault = 1;
                    t.eval();
                    t.closed();
                    t.tick();
                    t.stop_cleanly(false); // independent hard is not a local integrity syndrome
                    t.check(t.n.command_edges == 0, "late dedicated hard accepted old command");
                } else {
                    t.d.current_safe = 0;
                    t.pay_command(t.command());
                    t.consume(t.command(), kUnsafe, 3);
                    t.check(t.n.command_edges == 1 && !t.d.fault,
                            "typed soft unsafe refusal was mislabeled as a broken identity");
                }
                t.check(t.n.pair_edges == 0 && t.n.ack_edges == 0,
                        "unsafe command owed a lower payment");
            });
        run(n, hard ? "hard loss in OFFER" : "quiet loss on would-be apply edge",
            kB, [hard](Test& t) {
                ready_for_apply(t);
                t.d.pair_ready = 1;
                t.d.current_safe = hard;
                t.d.hard_fault = hard;
                t.eval();
                t.closed();
                t.tick();
                t.consume(t.command(), kUnsafe, 3);
                t.check(!t.d.fault && t.n.pair_edges == 0 && t.n.ack_edges == 0,
                        "timely independent refusal fell through to the lower apply");
            });
        run(n, hard ? "hard fault plus genuine exact ACK" : "quiet loss plus genuine exact ACK",
            kA, [hard](Test& t) {
                ready_for_ack(t);
                t.d.current_safe = hard;
                t.d.hard_fault = hard;
                t.offer_ack(t.id.pair());
                t.closed();
                t.tick();
                t.stop_cleanly(false);
                t.check(t.d.collector_mask == 0 && t.d.collector_detached && t.n.pair_edges == 1,
                        "actual modeled pre-fault mask change was not present");
                t.d.current_safe = 1;
                t.d.hard_fault = 0;
                t.eval(); // original ACK remains an unmodified non-paying head
                t.closed();
                t.tick();
                t.stop_cleanly(true);
                t.check(t.n.ack_edges == 0 && t.n.result_applied == 0,
                        "late quiet repair minted already-lost success");
            });
    }
    run(n, "reappearance after sampled actual detachment", kB, [](Test& t) {
        ready_for_ack(t);
        t.d.collector_mask = kOld;
        t.d.collector_detached = 0;
        t.eval();
        t.closed();
        t.tick();
        t.stop_cleanly(true);
        t.check(t.n.pair_edges == 1 && t.n.ack_edges == 0,
                "prior seen-empty bit authorized reopened old ownership");
    });
    for (const unsigned i : {0u, 2u, 6u, 8u}) {
        run(n, "retained actual scope changed despite genuine clear", kA, [i](Test& t) {
            ready_for_ack(t);
            auto other = t.id.outer();
            other[i] ^= 1;
            put(t.d.actual_scope, other);
            t.offer_ack(t.id.pair());
            refuse_active_ack(t);
        });
    }
}

enum class Stage { Command, Offer, Observe };
struct PeerField {
    std::string_view label;
    unsigned slot0_bit, stride;
};
constexpr std::array<PeerField, 8> kPeerFields{{
    {"peer original B-paid", 0, 1},
    {"peer original W0-paid", 2, 2},
    {"peer original W1-paid", 3, 2},
    {"peer failed custody", 6, 1},
    {"peer ordinary loan", 8, 1},
    {"peer prepared", 10, 1},
    {"peer epoch high bit", 43, 32},
    {"peer live lease", 76, 1}
}};

void retained_peer(Counts& n) {
    for (const auto peer : kPeerFields) {
        for (const auto stage : {Stage::Command, Stage::Offer, Stage::Observe}) {
            const auto& identity = stage == Stage::Offer ? kA : kB;
            const auto stage_name = stage == Stage::Command ? " before command"
                                  : stage == Stage::Offer ? " before apply" : " before ACK";
            run(n, std::string(peer.label) + stage_name, identity, [peer, stage](Test& t) {
                t.book();
                if (stage != Stage::Command)
                    t.pay_command(t.command());
                if (stage == Stage::Observe) {
                    t.apply();
                    t.observed();
                }
                auto changed = t.id.lenders();
                const unsigned opposite = t.id.slot ^ 1u;
                const unsigned bit = peer.slot0_bit + peer.stride * opposite;
                changed[bit / 32] ^= Word{1} << (bit % 32);
                put(t.d.actual_lenders, changed);
                t.d.pair_ready = 1;
                if (stage == Stage::Command)
                    t.d.cmd_valid = 1;
                if (stage == Stage::Observe)
                    t.offer_ack(t.id.pair());
                t.eval();
                t.closed();
                t.tick();
                t.check(t.d.fault && !t.d.ack_ready, "peer drift was not diagnosed as lost retained scope");
                if (stage == Stage::Offer) {
                    t.consume(t.command(), kUnsafe, 2);
                    t.check(t.n.pair_edges == 0, "one peer field enabled a new pair apply");
                } else {
                    t.stop_cleanly(true);
                    t.check(t.n.pair_edges == (stage == Stage::Observe ? 1u : 0u),
                            "wrong number of earlier actual pair applies under peer drift");
                }
                t.check(t.n.ack_edges == 0 && t.n.result_applied == 0,
                        "peer drift spent acknowledged detachment");
            });
        }
    }
}

void held_result(Counts& n) {
    for (const unsigned status : {kApplied, kBadCommand, kUnsafe}) {
        run(n, "immutable original receipt under late hard and raw/peer drift", kB, [status](Test& t) {
            auto c = t.command();
            if (status == kApplied) {
                ready_for_ack(t);
                t.ack_success(c);
            } else {
                t.book();
                if (status == kBadCommand)
                    c.tags[2] ^= 0x10000;
                else
                    t.d.current_safe = 0;
                t.pay_command(c);
                t.expect_result(c, status);
            }
            for (unsigned i = 0; i < 3; ++i) {
                t.expect_result(c, status);
                t.tick();
            }
            t.d.current_safe = 0;
            t.d.hard_fault = 1;
            t.d.route_and_group_retained = 0;
            t.d.collector_mask = 5;
            t.d.collector_detached = 0;
            t.d.actual_scope[1] ^= 0x80;
            t.d.actual_lenders[0] ^= 1;
            t.d.prior_scope[0] ^= 0x80;
            t.d.prior_tags[0] ^= 0x10;
            t.offer_ack(t.id.pair()); // new bad lower echo cannot replace the promised host report
            t.consume(c, status, 8);
            t.check(t.d.fault && t.n.ack_edges == (status == kApplied ? 1u : 0u),
                    "late echo paid a second ACK or suppressed already-advertised result");
            t.tick();
            t.closed();
            t.check(t.n.result_applied + t.n.result_bad + t.n.result_unsafe == 1,
                    "late independent faults changed/duplicated result payment");
        });
    }
}

using Exercise = void (*)(Counts&);
struct Mode {
    std::string_view arg, suffix;
    unsigned cases;
    Exercise test;
};

constexpr std::array<Mode, 10> kModes{{
    {"", "boundary", 2, positive},
    {"--paid-denials", "paid_denials", 3, denied_prior_status},
    {"--prior-mismatch", "prior_mismatch", 11, prior_mismatch},
    {"--debt-fences", "debt_fences", 29, debt_fences},
    {"--wrong-command", "wrong_command", 13, wrong_command},
    {"--early-ack", "early_ack", 6, early_ack},
    {"--wrong-ack", "wrong_ack", 29, wrong_ack},
    {"--late-unsafe", "late_unsafe", 11, late_unsafe},
    {"--retained-peer", "retained_peer", 24, retained_peer},
    {"--held-result", "held_result", 3, held_result}
}};

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    if (argc > 2) {
        std::cerr << "expected zero or one P128 unit test option\n";
        return 2;
    }
    const std::string_view arg = argc == 2 ? argv[1] : "";
    for (const auto& mode : kModes) {
        if (mode.arg != arg)
            continue;
        try {
            Counts n;
            mode.test(n);
            if (n.cases != mode.cases)
                throw std::runtime_error("directed case inventory changed");
            std::cout << "PASS dxa_failed_pair_receipt_detach_owner_" << mode.suffix
                      << " checks=" << n.checks << " cycles=" << n.cycles
                      << " cases=" << n.cases << " prior_pulses=" << n.prior_pulses
                      << " prior_applied_pulses=" << n.prior_applied_pulses
                      << " command_edges=" << n.command_edges << " pair_edges=" << n.pair_edges
                      << " ack_edges=" << n.ack_edges << " applied=" << n.result_applied
                      << " bad=" << n.result_bad << " unsafe=" << n.result_unsafe
                      << " held_result_cycles=" << n.held_result_cycles << '\n';
            return 0;
        } catch (const std::exception& e) {
            std::cerr << "FAIL dxa_failed_pair_receipt_detach_owner_" << mode.suffix
                      << " " << e.what() << '\n';
            return 1;
        }
    }
    std::cerr << "unknown P128 isolated owner mode: " << arg << '\n';
    return 2;
}
