// SPDX-License-Identifier: Apache-2.0
#include "dxa_guarded_completion_store.h"

#include <limits>

namespace vortex::dxa::sim {
namespace {
constexpr std::uint64_t base_address = 0x1000;
constexpr std::uint64_t line_size = 64;
constexpr std::uint64_t delay = 3;
constexpr unsigned maximum_paid = 4; // Two lines each for the two bounded slots.
constexpr std::uint8_t okay = 0, slverr = 2;
}

CompletionStore::CompletionStore(std::optional<unsigned> one_shot_error) noexcept
    : fault_(one_shot_error && (*one_shot_error == 0u || *one_shot_error > maximum_paid)),
      one_shot_error_(one_shot_error) {}

bool CompletionStore::reject() noexcept {
    fault_ = true;
    return false;
}

void CompletionStore::join() noexcept {
    if (!address_ || !write_ || due_)
        return;
    if (clock_ > std::numeric_limits<std::uint64_t>::max() - delay) {
        fault_ = true;
        return;
    }
    // At most one pair is joined, so paid_ is also the exact prior ordinal
    // frontier. Latch the outcome with this pair's existing due cycle.
    joined_error_ = one_shot_error_ && *one_shot_error_ == paid_ + 1u;
    due_ = clock_ + delay;
}

bool CompletionStore::accept_address(const Address& event) noexcept {
    if (!aw_ready() || paid_ >= maximum_paid
        || event.address != base_address + line_size * (paid_ & 1u)
        || event.id != 0 || event.length != 0 || event.size != 6 || event.burst != 1)
        return reject();
    address_ = event;
    join();
    return true;
}

bool CompletionStore::accept_write(const Write& event) noexcept {
    if (!w_ready() || paid_ >= maximum_paid
        || event.strobe != std::numeric_limits<std::uint64_t>::max() || !event.last)
        return reject();
    write_ = event;
    join();
    return true;
}

std::optional<CompletionStore::Response> CompletionStore::response() const noexcept {
    if (!due_ || *due_ > clock_)
        return std::nullopt;
    return Response{address_->id, joined_error_ ? slverr : okay};
}

bool CompletionStore::pay(std::uint8_t exact_id) noexcept {
    const auto owed = response();
    if (!owed || owed->id != exact_id)
        return reject();
    if (owed->code == okay)
        memory_[paid_ & 1u] = write_->bytes;
    else
        ++paid_injected_errors_;
    ++paid_;
    address_.reset();
    write_.reset();
    due_.reset();
    joined_error_ = false;
    return true;
}

bool CompletionStore::advance() noexcept {
    if (clock_ == std::numeric_limits<std::uint64_t>::max())
        return reject();
    ++clock_;
    return true; // Advance already owned movement even after a later bad event.
}

} // namespace vortex::dxa::sim
