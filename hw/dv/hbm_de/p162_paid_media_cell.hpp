// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <cstdint>

namespace p162 {

// Testbench only: one output beat in the synthetic modeled PHY.
// Implicitly follows exactly one admission per direction, not full HBM semantics.
class PaidMediaCell final {
public:
    using Code = std::array<std::uint8_t, 72>;
    using BeatIndex = std::uint32_t;
    struct Key {
        BeatIndex beat;
        unsigned channel;
        unsigned token;
        constexpr bool operator==(const Key& other) const {
            return beat == other.beat && channel == other.channel && token == other.token;
        }
    };
    enum class ReadMode : std::uint8_t { Match, ValidWrongCodeword, MediaError };
    struct ReadReturn {
        Key key;
        Code bytes;
        bool media_error;
    };

    explicit constexpr PaidMediaCell(BeatIndex destination) : destination_(destination) {}

    constexpr bool begin_write(Key key, const Code& accepted_phy_input) {
        if (phase_ != Phase::Empty || !owns(key)) return false;
        write_key_ = key;
        pending_ = accepted_phy_input;
        phase_ = Phase::WriteOutstanding;
        return true;
    }

    constexpr bool accept_write_completion(Key key, bool media_error) {
        if (phase_ != Phase::WriteOutstanding || !(key == write_key_)) return false;
        if (media_error) {
            pending_ = {};
            phase_ = Phase::WriteError;
        } else {
            stored_ = pending_;
            pending_ = {};
            phase_ = Phase::Stored;
        }
        return true;
    }

    constexpr bool begin_read(Key key) {
        if (phase_ != Phase::Stored || !owns(key)) return false;
        read_key_ = key;
        phase_ = Phase::ReadOutstanding;
        return true;
    }

    // The caller supplies the independent 72-byte SECDED XOR mask
    // only when exercising ValidWrongCodeword in a dedicated negative run.
    constexpr bool offer_read_completion(Key key, ReadMode mode, const Code& perturbation,
                                         ReadReturn& out) const {
        if (phase_ != Phase::ReadOutstanding || !(key == read_key_)) return false;
        switch (mode) {
        case ReadMode::Match:
            out = {read_key_, stored_, false};
            return true;
        case ReadMode::ValidWrongCodeword: {
            Code result = stored_;
            for (unsigned i = 0; i < result.size(); ++i)
                result[i] ^= perturbation[i];
            if (result == stored_) return false;
            out = {read_key_, result, false};
            return true;
        }
        case ReadMode::MediaError:
            out = {read_key_, {}, true};
            return true;
        }
        return false;
    }

    constexpr bool accept_read_completion(Key key) {
        if (phase_ != Phase::ReadOutstanding || !(key == read_key_)) return false;
        phase_ = Phase::Complete;
        return true;
    }

private:
    enum class Phase : std::uint8_t { Empty, WriteOutstanding, WriteError, Stored,
                                      ReadOutstanding, Complete };
    constexpr bool owns(Key key) const {
        return key.beat == destination_ && key.channel < 2 && key.channel == (key.beat & 1)
            && key.token < 64;
    }

    const BeatIndex destination_;
    Phase phase_ = Phase::Empty;
    Key write_key_{};
    Key read_key_{};
    Code pending_{};
    Code stored_{};
};

} // namespace p162
