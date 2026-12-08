// SPDX-License-Identifier: Apache-2.0
//
// Isolated real snapshot buffer and abort-disposal path. Guard results,
// original client and the already qualified disposal predicate are BFMs.
// No stock P120 path, media device, source release or data erasure is tested.

#include "VVX_dxa_v2_guarded_source_read_buffer_abort_disposal.h"
#include "verilated.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
using Top = VVX_dxa_v2_guarded_source_read_buffer_abort_disposal;
using Data = std::array<uint32_t, 16>;
constexpr uint32_t Base = 0x3080, End = Base + 128;
constexpr unsigned Hold = 8, Short = 3;
enum class Stage { Idle, Offer, Wait, Reply };
enum class Mode { Directed, Healthy, WrongSlot, WrongGroup, WrongSource, WideWindow, RawClient };

struct Scope {
    bool slot;
    uint32_t source, group, base, end;
    bool operator==(const Scope& b) const {
        return slot == b.slot && source == b.source && group == b.group && base == b.base && end == b.end;
    }
};

struct Read {
    uint32_t beat;
    unsigned tag;
    bool operator==(const Read& b) const { return beat == b.beat && tag == b.tag; }
};

struct Terminal {
    unsigned tag;
    Data data;
    bool error;
};

constexpr Scope old{true, 0x89aa0120, 0xb1230170, Base, End};
constexpr Scope fresh{false, 0xa9aa0140, 0xc2210180, Base, End};
constexpr Read first{Base >> 6, 0xc5}, again{Base >> 6, 0xff}, upper{(Base + 64) >> 6, 0xe1};
constexpr Read closed_hit{Base >> 6, 0xed}, rescope_read{Base >> 6, 0x89};

Data pattern(unsigned salt) {
    Data d{};
    for (unsigned i = 0; i < 64; ++i)
        d[i / 4] |= uint32_t(uint8_t((29 * i + 11 * (i / 7) + 0x47) ^ salt)) << (8 * (i % 4));
    return d;
}

const Data data_old = pattern(0x22), data_fresh = pattern(0xa9);

template <typename V>
Data unpack(const V& v) {
    Data d{};
    for (std::size_t i = 0; i < d.size(); ++i)
        d[i] = v[i];
    return d;
}

template <typename V>
void load(V& v, const Data& d) {
    for (std::size_t i = 0; i < d.size(); ++i)
        v[i] = d[i];
}

struct Count {
    unsigned cycles = 0, checks = 0, open = 0, close = 0, client = 0, hit = 0, miss = 0;
    unsigned issue = 0, pay = 0, fill = 0, media_pay = 0, client_pay = 0;
    unsigned offer_hold = 0, error_hold = 0, owed_hold = 0, ack_hold = 0;
    unsigned dispose_owed = 0, dispose_reply = 0, qualification = 0, hard = 0;
    unsigned wrong = 0, raw_hold = 0, dispose = 0, ack = 0;
};

class Bench {
public:
    explicit Bench(VerilatedContext& ctx);
    void label(const char* t) { label_ = t; }
    void open(Scope s);
    void close();
    void client(Read r);
    void lower_issue();
    void await_guard();
    void return_guard(const Data& d = {}, bool error = false);
    void hold_client(unsigned n);
    void take_client();
    void miss_read(Read r, const Data& d);
    void offer_dispose(Scope s, bool live);
    void preview(Scope s, bool expected);
    void permit(bool live, bool hard = false);
    void hold_dispose(unsigned n);
    void consume_dispose();
    void hold_ack(unsigned n);
    void take_ack();
    void hold_raw();
    void finish(Mode mode);

private:
    void need(bool good, const char* reason) {
        ++n_.checks;
        if (!good)
            throw std::runtime_error(std::string(label_) + " c" + std::to_string(n_.cycles) + ": " + reason);
    }
    void eval() { d_.clk = 0; d_.eval(); }
    void step();
    void monitor();
    Scope scope_bits() const;
    Scope dispose_bits() const;
    Scope ack_bits() const;
    void drive_scope(Scope s);
    void drive_dispose(Scope s);
    unsigned index(Read r) const;

    Top d_;
    Count n_;
    const char* label_ = "reset";
    Stage state_ = Stage::Idle;
    std::optional<Scope> scope_, disposal_;
    std::optional<Read> input_, owned_, issued_;
    std::optional<Terminal> lower_, response_;
    std::array<Data, 2> cached_{};
    unsigned mask_ = 0;
    bool media_ = false, disposed_ = false, ack_ = false, dispose_offered_ = false;
};

Bench::Bench(VerilatedContext& ctx) : d_(&ctx) {
    d_.reset = 1;
    d_.scope_open_fire = d_.scope_close_fire = d_.scope_lease_active = d_.scope_transport_fault = 0;
    d_.client_req_valid = d_.client_req_op = d_.client_req_tag = d_.client_req_beat = 0;
    d_.client_req_strobe = d_.client_rsp_ready = 0;
    load(d_.client_req_data, {});
    d_.guard_req_ready = 0;
    d_.guard_rsp_valid = d_.guard_rsp_op = d_.guard_rsp_tag = d_.guard_rsp_corrected = d_.guard_rsp_error = 0;
    load(d_.guard_rsp_data, {});
    d_.dispose_valid = d_.dispose_live = d_.dispose_hard_fault = d_.dispose_ack_ready = 0;
    drive_scope(old);
    drive_dispose(old);
    for (unsigned i = 0; i < 3; ++i)
        step();
    d_.reset = 0;
    step();
}
Scope Bench::scope_bits() const {
    return {bool(d_.scope_slot), d_.scope_source_epoch, d_.scope_group_epoch,
            d_.scope_source_base, d_.scope_source_end};
}
Scope Bench::dispose_bits() const {
    return {bool(d_.dispose_slot), d_.dispose_source_epoch, d_.dispose_group_epoch, d_.dispose_base, d_.dispose_end};
}
Scope Bench::ack_bits() const {
    return {bool(d_.dispose_ack_slot), d_.dispose_ack_source_epoch, d_.dispose_ack_group_epoch,
            d_.dispose_ack_base, d_.dispose_ack_end};
}
void Bench::drive_scope(Scope s) {
    d_.scope_slot = s.slot;
    d_.scope_source_epoch = s.source;
    d_.scope_group_epoch = s.group;
    d_.scope_source_base = s.base;
    d_.scope_source_end = s.end;
}
void Bench::drive_dispose(Scope s) {
    d_.dispose_slot = s.slot;
    d_.dispose_source_epoch = s.source;
    d_.dispose_group_epoch = s.group;
    d_.dispose_base = s.base;
    d_.dispose_end = s.end;
}
unsigned Bench::index(Read r) const {
    return r.beat - (scope_->base >> 6);
}

void Bench::step() {
    eval();
    if (!d_.reset) {
        monitor();
    } else {
        need(!d_.scope_active && !d_.client_req_ready && !d_.client_rsp_valid && !d_.guard_req_valid
             && !d_.guard_rsp_ready && !d_.dispose_ready && !d_.dispose_ack_valid && !d_.disposed,
             "reset exposed a false client, snapshot, guard or disposal ownership edge");
    }
    d_.clk = 1;
    d_.eval();
    eval();
    ++n_.cycles;
}

void Bench::monitor() {
    const bool idle = state_ == Stage::Idle, offer = state_ == Stage::Offer, reply = state_ == Stage::Reply;
    const bool active = scope_.has_value();
    const bool visible_lower = lower_.has_value();
    const Read wire_in{d_.client_req_beat, d_.client_req_tag};
    const bool owned_address = active && (wire_in.beat == (scope_->base >> 6) || wire_in.beat == (scope_->base >> 6) + 1);
    const bool expected_client_ready = idle && active && d_.scope_lease_active && owned_address
        && !d_.scope_open_fire && !d_.scope_close_fire && !d_.scope_transport_fault && !media_;
    const bool client_take = input_ && expected_client_ready;
    const bool hit = client_take && (mask_ & (1u << index(*input_)));
    const bool pay = state_ == Stage::Wait && visible_lower && issued_ && lower_->tag == issued_->tag;
    const bool fill = pay && !lower_->error;
    const bool media_pay = pay && lower_->error && index(*issued_) == 1;
    const bool correct_dispose = active && dispose_bits() == *scope_;
    const bool ready = idle && active && d_.scope_lease_active && media_ && mask_ == 1
        && !disposed_ && !ack_ && correct_dispose && d_.dispose_live && !d_.dispose_hard_fault
        && !d_.scope_open_fire && !d_.scope_close_fire && !input_ && !visible_lower;
    const bool take = dispose_offered_ && ready;
    const bool take_ack = ack_ && d_.dispose_ack_ready;

    need(bool(d_.scope_active) == active && bool(d_.scope_read_error) == media_ && bool(d_.idle) == idle
         && bool(d_.disposed) == disposed_ && d_.snapshot_valid_mask == mask_ && !d_.protocol_fault,
         "scope, sticky media, snapshot authority or independent protocol state changed without an earned edge");
    if (active)
        need(scope_bits() == *scope_ && d_.scope_lease_active,
             "real old scope is not continuously tied to its original matched selected loan");
    need(d_.client_req_op == 0 && !d_.client_req_strobe && unpack(d_.client_req_data) == Data{},
         "upstream BFM did not present a legal ordinary source READ");
    need(bool(d_.client_req_valid) == bool(input_) && (!input_ || wire_in == *input_)
         && bool(d_.client_req_ready) == expected_client_ready && bool(d_.demand_fire) == client_take
         && bool(d_.hit_fire) == hit && bool(d_.miss_fire) == (client_take && !hit),
         "legal raw READ was not held, falsely fired after media, or used the wrong snapshot generation");
    need(bool(d_.guard_req_valid) == offer && d_.guard_rsp_ready
         && bool(d_.guard_pay_fire) == pay && bool(d_.snapshot_fill_fire) == fill,
         "actual guard owner/terminal credit skipped, duplicated or minted snapshot bytes early");
    need(bool(d_.dispose_media_error_paid) == media_pay
         && d_.dispose_media_error_beat == (media_pay ? issued_->beat : 0),
         "exact matching canonical upper media error did not uniquely certify its original beat");
    need(bool(d_.dispose_valid) == dispose_offered_
         && (!disposal_ || dispose_bits() == *disposal_)
         && bool(d_.dispose_ready) == ready && bool(d_.dispose_taken) == take,
         "wrong/raw/owed/unqualified disposal paid or an exact qualified old snapshot refused");
    need(bool(d_.dispose_ack_valid) == ack_ && bool(d_.client_rsp_valid) == reply,
         "private or client result appeared early, withdrew, or was duplicated");
    if (ack_) {
        need(active && ack_bits() == *scope_ && disposed_ && media_
             && d_.dispose_ack_prior_mask == 1 && !d_.dispose_ack_current_mask
             && !d_.dispose_ack_status && !mask_,
             "held disposal result changed full old scope, exact status or once-cleared mask");
        if (!d_.dispose_ack_ready)
            ++n_.ack_hold;
    }
    if (reply) {
        need(owned_ && response_ && d_.client_rsp_op == 0 && d_.client_rsp_tag == response_->tag
             && !d_.client_rsp_corrected && bool(d_.client_rsp_error) == response_->error
             && unpack(d_.client_rsp_data) == response_->data,
             "held original READ lost exact clean word/tag or canonical real media-error result");
        if (!d_.client_rsp_ready && response_->error)
            ++n_.error_hold;
    }
    if (offer) {
        need(owned_ && Read{d_.guard_req_beat, d_.guard_req_tag} == *owned_
             && !d_.guard_req_op && !d_.guard_req_strobe && unpack(d_.guard_req_data) == Data{}
             && !(d_.guard_req_beat >> 25) && !issued_,
             "actual old guard request did not retain exact widened READ address/tag/zero operands");
        if (!d_.guard_req_ready)
            ++n_.offer_hold;
    }
    need(bool(d_.guard_rsp_valid) == visible_lower, "model changed a valid response before genuine acceptance");
    if (visible_lower) {
        need(issued_ && pay && !d_.guard_rsp_op && !d_.guard_rsp_corrected
             && d_.guard_rsp_tag == issued_->tag && d_.guard_rsp_tag == lower_->tag
             && bool(d_.guard_rsp_error) == lower_->error && unpack(d_.guard_rsp_data) == lower_->data
             && (!lower_->error || lower_->data == Data{}),
             "downstream BFM returned a malformed or unowned genuine lower beat");
    }

    if (state_ == Stage::Wait && !visible_lower)
        ++n_.owed_hold;
    if (input_ && media_ && !client_take)
        ++n_.raw_hold;
    if (dispose_offered_) {
        if (!idle && !reply)
            ++n_.dispose_owed;
        if (reply)
            ++n_.dispose_reply;
        if (idle && media_ && !d_.dispose_live)
            ++n_.qualification;
        if (idle && media_ && d_.dispose_hard_fault)
            ++n_.hard;
        if (idle && media_ && !correct_dispose)
            ++n_.wrong;
    }

    if (d_.scope_open_fire) {
        const auto s = scope_bits();
        need(!active && idle && d_.scope_lease_active && !d_.scope_close_fire && !input_ && !visible_lower
             && s.source && s.group && !(s.base & 127) && s.end == s.base + 128,
             "fixture opened a scope before actual prior finite state was closed");
        scope_ = s;
        media_ = false;
        mask_ = 0;
        ++n_.open;
    } else if (d_.scope_close_fire) {
        need(active && idle && !input_ && !visible_lower && !d_.scope_transport_fault && !media_ && !disposed_,
             "fixture tried to describe a failed scope as a healthy checked close");
        scope_.reset();
        mask_ = 0;
        ++n_.close;
    }

    if (take) {
        need(!pay && !client_take && !reply && !offer && media_ && correct_dispose && mask_ == 1,
             "private dispose tried to pull ordinary debt or non-original authority into its payment");
        mask_ = 0;
        disposed_ = ack_ = true;
        ++n_.dispose;
        // No destruction claim: the cached diagnostic model values still
        // exist; only the accepted snapshot-valid authority has changed.
    } else if (take_ack) {
        ack_ = false;
        ++n_.ack;
    }

    if (client_take) {
        need(scope_ && input_, "true demand is missing its original scope/request");
        owned_ = input_;
        input_.reset();
        ++n_.client;
        if (hit) {
            response_ = Terminal{owned_->tag, cached_[index(*owned_)], false};
            state_ = Stage::Reply;
            ++n_.hit;
        } else {
            state_ = Stage::Offer;
            ++n_.miss;
        }
    } else if (offer && d_.guard_req_ready) {
        issued_ = Read{d_.guard_req_beat, d_.guard_req_tag};
        state_ = Stage::Wait;
        ++n_.issue;
    } else if (pay) {
        need(issued_ && owned_ && *issued_ == *owned_ && lower_, "actual lower terminal lacked real original debt");
        response_ = *lower_;
        ++n_.pay;
        if (fill) {
            const unsigned i = index(*issued_);
            cached_[i] = lower_->data;
            mask_ |= 1u << i;
            ++n_.fill;
        }
        if (lower_->error)
            media_ = true;
        n_.media_pay += unsigned(media_pay);
        lower_.reset();
        issued_.reset();
        state_ = Stage::Reply;
    } else if (reply && d_.client_rsp_ready) {
        state_ = Stage::Idle;
        owned_.reset();
        response_.reset();
        ++n_.client_pay;
    }
}

void Bench::open(Scope s) {
    need(!scope_ && state_ == Stage::Idle && !input_ && !issued_ && !ack_ && !d_.scope_active,
         "old healthy scope did not finish before new exact open");
    drive_scope(s);
    d_.scope_lease_active = 1;
    d_.scope_open_fire = 1;
    step();
    d_.scope_open_fire = 0;
    eval();
    need(scope_ && *scope_ == s && d_.scope_active && !d_.scope_read_error && !d_.snapshot_valid_mask,
         "actual exact bounded open did not establish fresh empty authority");
}

void Bench::close() {
    need(scope_ && !media_ && state_ == Stage::Idle && !input_ && !issued_ && !ack_ && d_.scope_active,
         "healthy close test is not at its genuine drained old scope");
    d_.scope_close_fire = 1;
    step();
    d_.scope_close_fire = 0;
    eval();
    need(!scope_ && !d_.scope_active && !d_.scope_read_error && !d_.snapshot_valid_mask && !d_.disposed,
         "ordinary checked healthy close did not drop exactly the old authority");
}

void Bench::client(Read r) {
    need(scope_ && state_ == Stage::Idle && !input_ && !media_ && !d_.client_req_valid,
         "fixture placed a new ordinary client demand while old authority or debt prohibited it");
    input_ = r;
    d_.client_req_beat = r.beat;
    d_.client_req_tag = r.tag;
    d_.client_req_valid = 1;
    step();
    d_.client_req_valid = 0;
    eval();
    need(!input_ && owned_ && *owned_ == r && !d_.demand_fire,
         "real client did not accept and preserve its original full tag/beat");
}

void Bench::lower_issue() {
    need(state_ == Stage::Offer && d_.guard_req_valid && !issued_ && !d_.guard_req_ready,
         "fixture did not have a real new lower READ to hold and then accept");
    for (unsigned i = 0; i < Hold; ++i)
        step();
    d_.guard_req_ready = 1;
    step();
    d_.guard_req_ready = 0;
    eval();
    need(state_ == Stage::Wait && issued_ && !d_.guard_req_valid && !d_.client_rsp_valid,
         "actual old lower READ did not create precisely one owed original command");
}

void Bench::await_guard() {
    need(state_ == Stage::Wait && issued_ && !lower_, "fixture is not delaying an actually owed guard terminal");
    for (unsigned i = 0; i < Hold; ++i)
        step();
}

void Bench::return_guard(const Data& data, bool error) {
    need(issued_ && state_ == Stage::Wait && !lower_ && !d_.guard_rsp_valid,
         "fixture cannot return before a distinct actual lower command acceptance");
    lower_ = Terminal{issued_->tag, data, error};
    d_.guard_rsp_tag = issued_->tag;
    d_.guard_rsp_error = error;
    load(d_.guard_rsp_data, data);
    d_.guard_rsp_valid = 1;
    step();
    d_.guard_rsp_valid = d_.guard_rsp_error = 0;
    eval();
    need(!lower_ && state_ == Stage::Reply && d_.client_rsp_valid,
         "matching paid lower guard result did not create actual held upstream REPLY");
}

void Bench::hold_client(unsigned n) {
    need(state_ == Stage::Reply && d_.client_rsp_valid && !d_.client_rsp_ready && owned_,
         "fixture is not holding a genuine pending upstream client terminal");
    for (unsigned i = 0; i < n; ++i)
        step();
}

void Bench::take_client() {
    need(state_ == Stage::Reply && d_.client_rsp_valid && !d_.client_rsp_ready,
         "fixture tried to pay a nonexistent original upstream result");
    d_.client_rsp_ready = 1;
    step();
    d_.client_rsp_ready = 0;
    eval();
    need(state_ == Stage::Idle && !d_.client_rsp_valid && !owned_ && !issued_ && !response_,
         "exact original client result did not retire cleanly at its actual ready/valid edge");
}

void Bench::miss_read(Read r, const Data& data) {
    client(r);
    lower_issue();
    await_guard();
    return_guard(data);
    hold_client(Short);
    take_client();
}

void Bench::offer_dispose(Scope s, bool live) {
    need(!dispose_offered_ && !d_.dispose_valid && !ack_ && scope_ && !disposed_,
         "disposal BFM tried to replace a still-owned valid offer or held ACK");
    disposal_ = s;
    drive_dispose(s);
    dispose_offered_ = true;
    d_.dispose_valid = 1;
    permit(live);
}

void Bench::preview(Scope s, bool expected) {
    need(!dispose_offered_ && !d_.dispose_valid, "test would rewrite an older immutable disposal record");
    disposal_ = s;
    drive_dispose(s);
    eval();
    need(bool(d_.dispose_ready) == expected && !d_.dispose_taken,
         "prospective exact private disposal readiness is inconsistent without a valid handshake");
}

void Bench::permit(bool live, bool hard) {
    d_.dispose_live = live;
    d_.dispose_hard_fault = hard;
    eval();
}

void Bench::hold_dispose(unsigned n) {
    need(dispose_offered_ && d_.dispose_valid && !d_.dispose_ready && !d_.dispose_taken,
         "fixture did not present a real still-refused disposition offer");
    for (unsigned i = 0; i < n; ++i)
        step();
}

void Bench::consume_dispose() {
    need(dispose_offered_ && d_.dispose_valid && d_.dispose_ready && d_.dispose_taken
         && !d_.dispose_ack_valid && d_.snapshot_valid_mask == 1 && d_.scope_active,
         "exact original snapshot authority was not ready for its distinct selected edge");
    step();
    dispose_offered_ = false;
    d_.dispose_valid = 0;
    eval();
    need(ack_ && d_.dispose_ack_valid && d_.disposed && d_.scope_read_error && d_.scope_active
         && !d_.snapshot_valid_mask && !d_.client_req_ready && !d_.guard_req_valid,
         "true private dispose did not clear only selected snapshot authority while keeping old media/loan");
}

void Bench::hold_ack(unsigned n) {
    need(ack_ && d_.dispose_ack_valid && !d_.dispose_ack_ready,
         "fixture did not hold a genuine old disposal result");
    for (unsigned i = 0; i < n; ++i)
        step();
}

void Bench::take_ack() {
    need(ack_ && d_.dispose_ack_valid && !d_.dispose_ack_ready, "test tried to accept an absent disposal ACK");
    d_.dispose_ack_ready = 1;
    step();
    d_.dispose_ack_ready = 0;
    eval();
    need(!ack_ && !d_.dispose_ack_valid && d_.disposed && d_.scope_active && d_.scope_read_error,
         "paying the distinct result falsely reopened or closed the retained source/error");
}

void Bench::hold_raw() {
    need(scope_ && media_ && state_ == Stage::Idle && !input_ && !d_.client_req_valid,
         "test's ordinary raw probe was not an independent held valid original source request");
    input_ = closed_hit;
    d_.client_req_beat = input_->beat;
    d_.client_req_tag = input_->tag;
    d_.client_req_valid = 1;
    eval();
    need(!d_.client_req_ready && !d_.dispose_ready && !d_.hit_fire && !d_.miss_fire,
         "a new legal raw valid reclaimed cached data or was ignored by current disposal admission");
    for (unsigned i = 0; i < Hold; ++i)
        step();
    // Neither held requester nor held refusing disposal is withdrawn or
    // rewritten. This independent process ends with those offers intact.
}

void Bench::finish(Mode mode) {
    const bool good = mode == Mode::Directed, healthy = mode == Mode::Healthy, raw = mode == Mode::RawClient;
    const bool wrong = !good && !healthy && !raw;
    eval();
    need(bool(d_.scope_active) == !healthy && bool(d_.scope_read_error) == !healthy
         && bool(d_.disposed) == good && d_.snapshot_valid_mask == unsigned(wrong || raw)
         && !d_.protocol_fault && state_ == Stage::Idle && !owned_ && !issued_ && !response_
         && !d_.guard_req_valid && !d_.client_rsp_valid && !d_.dispose_ack_valid && !d_.dispose_ready
         && bool(d_.client_req_valid) == (raw || good) && bool(d_.dispose_valid) == (raw || wrong)
         && (!scope_ || scope_bits() == old) && d_.scope_lease_active,
         "local disposal incorrectly retired the existing source or refused traffic changed its authority");
    need(n_.open == (healthy ? 2u : 1u) && n_.close == (healthy ? 2u : 0u)
         && n_.client == 3 && n_.client_pay == n_.client && n_.hit == 1 && n_.miss == 2
         && n_.issue == n_.miss && n_.pay == n_.issue && n_.fill == (healthy ? 2u : 1u)
         && n_.media_pay == unsigned(!healthy) && n_.error_hold == (healthy ? 0u : Hold)
         && n_.offer_hold == 2 * Hold && n_.owed_hold == 2 * Hold
         && n_.dispose_owed == (good ? 2 * Hold + 2 : 0u) && n_.dispose_reply == (good ? Hold + 1 : 0u)
         && n_.qualification == (good ? Hold : 0u) && n_.hard == (good ? Short : 0u)
         && n_.wrong == (wrong ? Hold : 0u) && n_.raw_hold == ((raw || good) ? Hold : 0u)
         && n_.ack_hold == (good ? Hold : 0u) && n_.dispose == unsigned(good) && n_.ack == n_.dispose,
         "distinct original client/guard/disposal transfers and held refusal counts did not settle");

    const char* label = good ? "directed" : healthy ? "healthy_close" : raw ? "raw_client"
        : mode == Mode::WrongSlot ? "wrong_slot" : mode == Mode::WrongGroup ? "wrong_group"
        : mode == Mode::WrongSource ? "wrong_source" : "wide_window";
    std::cout << "PASS dxa_guarded_snapshot_disposal_" << label
              << " checks=" << n_.checks << " cycles=" << n_.cycles << " scope_open=" << n_.open
              << " healthy_close=" << n_.close << " client_demands=" << n_.client
              << " hits=" << n_.hit << " misses=" << n_.miss << " guard_issued=" << n_.issue
              << " guard_paid=" << n_.pay << " snapshot_fills=" << n_.fill << " upper_media_paid=" << n_.media_pay
              << " client_paid=" << n_.client_pay << " guard_offer_hold=" << n_.offer_hold
              << " guard_owed_hold=" << n_.owed_hold << " client_error_hold=" << n_.error_hold
              << " dispose_owed_hold=" << n_.dispose_owed << " dispose_reply_hold=" << n_.dispose_reply
              << " live_withheld=" << n_.qualification << " hard_gate=" << n_.hard
              << " wrong_hold=" << n_.wrong << " raw_hold=" << n_.raw_hold
              << " dispose_taken=" << n_.dispose << " dispose_ack_hold=" << n_.ack_hold
              << " dispose_ack_paid=" << n_.ack << " final_mask=" << mask_
              << " scope_active=" << unsigned(bool(scope_)) << " sticky_media=" << media_ << '\n';
    d_.final();
}

void exercise(Bench& b, Mode mode) {
    b.label("existing_exact_scope_and_lower_cached_bytes_from_true_guard_pay");
    b.open(old);
    b.miss_read(first, data_old);
    b.client(again);
    b.hold_client(Short);
    b.take_client();
    if (mode == Mode::Healthy) {
        b.label("ordinary_healthy_close_and_no_old_hit_in_fresh_same_address_context");
        b.permit(true);
        b.preview(old, false);
        b.close();
        b.open(fresh);
        b.miss_read(rescope_read, data_fresh);
        b.close();
        b.finish(mode);
        return;
    }

    const bool positive = mode == Mode::Directed;
    b.label("actual_upper_owned_lower_read_and_started_error_quarantine");
    b.client(upper);
    if (positive)
        b.offer_dispose(old, true);
    b.lower_issue();
    b.await_guard();
    b.return_guard({}, true);
    b.label("upper_error_genuinely_paid_but_original_client_REPLY_still_held");
    b.hold_client(Hold);
    if (positive)
        b.permit(false);
    b.take_client();

    if (positive) {
        b.label("no_disposal_while_upstream_qualifying_predicate_unpaid_or_live_hard_gate");
        b.hold_dispose(Hold);
        b.permit(true, true);
        b.hold_dispose(Short);

        b.label("one_exact_state_only_authority_disposal_then_immutable_ACK_after_live_drop");
        b.permit(true);
        b.consume_dispose();
        b.permit(false, true);
        b.hold_ack(Hold);
        b.take_ack();
        b.permit(true);
        b.preview(old, false);

        b.label("no_old_cached_hit_or_demand_after_disposal_with_original_lease_still_high");
        b.hold_raw();
    } else {
        b.permit(true);
        b.preview(old, true);
        if (mode == Mode::RawClient) {
            b.label("otherwise_ready_exact_disposal_refused_by_real_legal_old_client_VALID");
            b.offer_dispose(old, true);
            b.hold_raw();
        } else {
            b.label("one_wrong_identity_axis_kept_on_real_disposal_VALID");
            Scope bad = old;
            if (mode == Mode::WrongSlot)
                bad.slot = !old.slot;
            else if (mode == Mode::WrongGroup)
                bad.group ^= 0x01000000u;
            else if (mode == Mode::WrongSource)
                bad.source ^= 0x01000000u;
            else {
                Scope lower_base = old;
                lower_base.base -= 128;
                b.preview(lower_base, false);
                bad.end += 64;
            }
            b.offer_dispose(bad, true);
            b.hold_dispose(Hold);
        }
    }
    b.finish(mode);
}
} // namespace

int main(int argc, char** argv) {
    const std::string_view arg = argc == 2 ? argv[1] : "";
    try {
        Mode mode = Mode::Directed;
        if (argc == 2 && arg == "--healthy-close")
            mode = Mode::Healthy;
        else if (argc == 2 && arg == "--wrong-slot")
            mode = Mode::WrongSlot;
        else if (argc == 2 && arg == "--wrong-group")
            mode = Mode::WrongGroup;
        else if (argc == 2 && arg == "--wrong-source")
            mode = Mode::WrongSource;
        else if (argc == 2 && arg == "--wide-window")
            mode = Mode::WideWindow;
        else if (argc == 2 && arg == "--raw-client")
            mode = Mode::RawClient;
        else if (argc != 1)
            throw std::runtime_error("usage: tb_dxa_guarded_snapshot_disposal [--healthy-close|--wrong-slot|--wrong-group|--wrong-source|--wide-window|--raw-client]");
        VerilatedContext ctx;
        ctx.commandArgs(argc, argv);
        ctx.assertOn(true);
        Bench b(ctx);
        exercise(b, mode);
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL dxa_guarded_snapshot_disposal " << e.what() << '\n';
        return 1;
    }
}
