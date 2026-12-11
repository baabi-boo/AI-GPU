// SPDX-License-Identifier: Apache-2.0
#include "dxa_hbm_phy_media.h"

#include <limits>

namespace vortex::dxa::sim {
namespace {

constexpr std::uint64_t beat_bytes = 64;
constexpr std::uint64_t bank_count = 8;
constexpr std::uint64_t row_count = 1u << 15;
constexpr std::uint64_t column_count = 64;
constexpr std::uint8_t token_count = 64;
constexpr auto last_cycle = std::numeric_limits<std::uint64_t>::max();
static_assert(row_count * bank_count * column_count * max_lanes * beat_bytes - beat_bytes
              <= std::numeric_limits<std::uint32_t>::max());

bool absent(const Window& w) noexcept {
    return w.begin == 0 && w.end == 0 && !w.allow_preload && !w.allow_write;
}

std::uint64_t byte_address(const PhyCommand& command, std::size_t lane,
                           std::uint8_t lanes) noexcept {
    const auto local = (std::uint64_t{command.row} * bank_count + command.bank) * column_count
                     + command.column;
    return (local * lanes + static_cast<std::uint64_t>(lane)) * beat_bytes;
}

void increment(std::uint64_t& count) noexcept {
    if (count != std::numeric_limits<std::uint64_t>::max())
        ++count;
}

} // namespace

PhyMedia::PhyMedia(const MediaConfig& config) noexcept
    : config_(config) {
    if ((config_.lanes != 2 && config_.lanes != 4) || config_.latency == 0)
        return;

    const auto limit = row_count * bank_count * column_count * config_.lanes * beat_bytes;
    std::size_t total = 0;
    for (std::size_t i = 0; i < config_.windows.size(); ++i) {
        const auto& w = config_.windows[i];
        if (absent(w))
            continue;
        if (w.begin >= w.end || w.begin % beat_bytes != 0 || w.end % beat_bytes != 0 || w.end > limit)
            return;

        for (std::size_t k = 0; k < i; ++k) {
            const auto& older = config_.windows[k];
            if (!absent(older) && w.begin < older.end && older.begin < w.end)
                return;
        }

        const auto count = (std::uint64_t{w.end} - w.begin) / beat_bytes;
        if (count > max_beats - total)
            return;
        total += static_cast<std::size_t>(count);
    }
    if (total == 0)
        return;

    // Materialize the bounded allowlist once. Adjacent windows are allowed
    // and retain their own permissions; gaps never become storage locations.
    for (std::size_t window = 0; window < config_.windows.size(); ++window) {
        const auto& w = config_.windows[window];
        for (std::uint64_t address = w.begin; address < w.end; address += beat_bytes) {
            auto& cell = store_[used_++];
            // Exclusive end is a uint32_t field and above this address.
            cell.address = static_cast<std::uint32_t>(address);
            cell.window = window;
            cell.preloadable = w.allow_preload;
            cell.writable = w.allow_write;
        }
    }
    std::optional<std::uint32_t> fault_address = config_.one_shot_read_error;
    if (const auto& upset = config_.one_shot_codeword_upset) {
        if (fault_address || (upset->bit_count != 1u && upset->bit_count != 2u))
            return;
        fault_address = upset->address;
        // Little-endian byte zero of SECDED word zero. Encoded bits 2
        // and 4 carry payload data (Hamming positions 3 and 5).
        armed_codeword_mask_ = upset->bit_count == 1u ? std::uint8_t{0x04} : std::uint8_t{0x14};
    }
    if (fault_address) {
        const auto target = location(*fault_address);
        if (*fault_address % beat_bytes != 0 || !target
            || !store_[*target].preloadable || store_[*target].writable)
            return;
        armed_read_target_ = target;
    }
    if (const auto& after_commit = config_.one_shot_read_error_after_commit) {
        const auto target = location(*after_commit);
        if (fault_address || config_.one_shot_write_error || *after_commit % beat_bytes != 0
            || !target || !store_[*target].writable || store_[*target].preloadable)
            return;
        // A fresh writable slot can only become populated via pay() of a
        // matching successful WRITE. An early empty read never burns this arm.
        armed_read_target_ = target;
    }
    if (const auto& failure = config_.one_shot_write_error) {
        const auto target = location(failure->address);
        if (failure->address % beat_bytes != 0 || !target ||
            !store_[*target].writable || store_[*target].preloadable)
            return;
        armed_write_target_ = target;
        writes_before_error_ = failure->writes_before_error;
    }
    configured_ = true;
}

std::optional<std::size_t> PhyMedia::location(std::uint32_t address) const noexcept {
    for (std::size_t i = 0; i < used_; ++i) {
        if (store_[i].address == address)
            return i;
    }
    return std::nullopt;
}

bool PhyMedia::reject() noexcept {
    fault_ = true;
    return false;
}

bool PhyMedia::ready(std::size_t lane) const noexcept {
    if (!good() || lane >= config_.lanes || cycle_ > last_cycle - config_.latency)
        return false;
    const auto& state = lanes_[lane];
    return !state.pending && (!state.accepted_at || *state.accepted_at != cycle_);
}

std::optional<PhyCompletion> PhyMedia::completion(std::size_t lane) const noexcept {
    if (!configured_ || lane >= config_.lanes)
        return std::nullopt;
    const auto& pending = lanes_[lane].pending;
    if (!pending || cycle_ < pending->due)
        return std::nullopt;
    // A rejected fresh command or foreign payment cannot revoke an older
    // offered result, or change its token, data, or outcome.
    return pending->visible;
}

bool PhyMedia::idle() const noexcept {
    if (!configured_)
        return false;
    for (std::size_t i = 0; i < config_.lanes; ++i) {
        if (lanes_[i].pending)
            return false;
    }
    return true;
}

bool PhyMedia::preload(std::uint32_t address, const Codeword& bytes) noexcept {
    if (!good() || started_)
        return false;
    const auto index = location(address);
    if (!index)
        return false;
    auto& cell = store_[*index];
    if (!cell.preloadable || cell.populated)
        return false;
    cell.codeword = bytes;
    cell.populated = true;
    return true;
}

bool PhyMedia::accept(std::size_t lane, const PhyCommand& command) noexcept {
    if (!ready(lane) || command.bank >= bank_count || command.row >= row_count
        || command.column >= column_count || command.token >= token_count)
        return reject();

    auto& state = lanes_[lane];
    auto& row = state.open_rows[command.bank];
    switch (command.op) {
        case PhyOp::activate:
            if (row)
                return reject();
            row = command.row;
            increment(stats_.activated);
            break;
        case PhyOp::precharge:
            // In the stock scheduler PRE's row/column can be the request's
            // *next* row/column, or zero for refresh. Only its bank closes.
            if (!row)
                return reject();
            row.reset();
            increment(stats_.precharged);
            break;
        case PhyOp::refresh:
            if (row)
                return reject();
            increment(stats_.refreshes);
            break;
        case PhyOp::read:
        case PhyOp::write: {
            if (!row || *row != command.row)
                return reject();

            // Accepted fields and the static geometry prove this whole
            // widened address is representable; no lane body is aliased.
            const auto address = byte_address(command, lane, config_.lanes);
            const auto index = location(static_cast<std::uint32_t>(address));
            // A well-formed CAS without authorized, available storage is a
            // real accepted request with a later matched media error.
            Pending pending{};
            pending.visible.token = command.token;
            pending.due = cycle_ + config_.latency;
            pending.is_write = command.op == PhyOp::write;
            if (index) {
                pending.window = store_[*index].window;
                auto& traffic = stats_.window_traffic[*pending.window];
                increment(pending.is_write ? traffic.accepted_writes : traffic.accepted_reads);
            }
            if (pending.is_write) {
                increment(stats_.write_commands);
                if (index && store_[*index].writable) {
                    const bool armed = index == armed_write_target_;
                    if (armed && writes_before_error_ == 0) {
                        // A failed write owes an ordinary matched response but
                        // cannot change storage, even when its token pays.
                        pending.visible.media_error = true;
                        pending.write_error_injected = true;
                        armed_write_target_.reset();
                    } else {
                        if (armed) --writes_before_error_;
                        pending.write_location = index;
                        pending.write_codeword = command.write_codeword;
                    }
                } else {
                    pending.visible.media_error = true;
                }
            } else {
                increment(stats_.read_commands);
                if (!index || !store_[*index].populated) {
                    pending.visible.media_error = true;
                } else {
                    const bool inject = index == armed_read_target_;
                    // Keep the real read's original token and due tick.
                    // A codeword upset affects only the returned copy.
                    if (inject && armed_codeword_mask_ == 0) {
                        pending.visible.media_error = true;
                        pending.read_error_injected = true;
                    } else {
                        pending.visible.read_codeword = store_[*index].codeword;
                        if (inject) {
                            pending.visible.read_codeword[0] ^= armed_codeword_mask_;
                            pending.codeword_upset_injected = true;
                        }
                    }
                    if (inject)
                        armed_read_target_.reset();
                }
            }
            state.pending = pending;
            break;
        }
        default:
            return reject();
    }

    started_ = true;
    state.accepted_at = cycle_;
    return true;
}

bool PhyMedia::pay(std::size_t lane, std::uint8_t exact_token) noexcept {
    if (!configured_ || lane >= config_.lanes)
        return reject();
    auto& state = lanes_[lane];
    const auto& old = state.pending;
    if (!old || cycle_ < old->due || old->visible.token != exact_token)
        return reject();

    auto* traffic = old->window ? &stats_.window_traffic[*old->window] : nullptr;
    if (traffic)
        increment(old->is_write ? traffic->paid_writes : traffic->paid_reads);
    if (old->visible.media_error) {
        increment(stats_.paid_media_errors);
        if (traffic)
            increment(traffic->paid_errors);
        if (old->read_error_injected)
            increment(stats_.paid_injected_read_errors);
        if (old->write_error_injected)
            increment(stats_.paid_injected_write_errors);
    } else if (old->write_location) {
        auto& cell = store_[*old->write_location];
        cell.codeword = old->write_codeword;
        cell.populated = true;
        increment(stats_.committed_writes);
        if (traffic)
            increment(traffic->committed_writes);
    } else if (old->codeword_upset_injected) {
        increment(stats_.paid_injected_codewords);
    }

    increment(stats_.paid_completions);
    state.pending.reset();
    // READY reflects the pre-edge capacity, not a call-order bypass if this
    // paid receipt precedes accept() in the same sampled tick.
    state.accepted_at = cycle_;
    return true;
}

bool PhyMedia::advance() noexcept {
    if (!configured_ || cycle_ == last_cycle)
        return reject();
    // Continue aging real older obligations even after fresh admission faults.
    ++cycle_;
    started_ = true;
    return true;
}

} // namespace vortex::dxa::sim
