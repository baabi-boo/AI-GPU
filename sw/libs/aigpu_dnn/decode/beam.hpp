// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "trie.hpp"

namespace aigpu::dnn::decode::detail {

/// Prefix expansion admits every stay branch, regardless of the
/// per-frame token shortlist. The filter governs only new labels.
class BeamSearch {
public:
  explicit BeamSearch(const Sequence& batch)
      : batch_(batch), config_(batch.config),
        trie_(batch.slice(Trie), batch.model.nodes(), config_.blank),
        edges_(batch.slice(Links)), active_{batch.slice(Active)}, pending_{batch.slice(Pending)} {
    Candidate root;
    root.blank = Path::unit();
    root.symbol = config_.blank;
    active_.set(0, root);
    trie_.activate(0, 0);
  }

  BeamSearch(const Sequence&&) = delete;

  Status run() {
    for (size_t time = 0; time < batch_.target.frames; ++time) {
      Emission row = batch_.emission(time);
      Normalizer norm;
      Status status = batch_.analyze(time, row, norm);
      if (status != Status::ok) {
        return status;
      }
      continuations(row, norm);
      edges_.build(trie_, active_, kept_);
      Cut leaders(batch_.slice(Leaders), config_.beam);
      if (config_.top) {
        shortlist(row, norm, leaders);
      } else {
        for (size_t i = 0; i < config_.classes; ++i) {
          if (i != config_.blank) {
            expand(static_cast<uint32_t>(i), norm.log_probability(row, i), leaders);
          }
        }
      }
      for (size_t i = 0; i < kept_; ++i) {
        leaders.offer(pending_.get(i));
      }
      status = commit(leaders);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t i = 0; i < config_.paths; ++i) {
      Transcript result = batch_.transcript(i);
      if (i < kept_) {
        auto item = active_.get(i);
        Status status = trie_.extract(item.node, batch_.target.frames, result, item.total().log);
        if (status != Status::ok) {
          return status;
        }
      } else {
        result.discard();
      }
    }
    return Status::ok;
  }

private:
  const Sequence& batch_;
  const Config& config_;
  TrieTable trie_;
  ActiveEdges edges_;
  Table active_;
  Table pending_;
  size_t kept_ = 1;

  void continuations(const Emission& row, const Normalizer& norm) {
    auto blank = norm.log_probability(row, config_.blank);
    for (size_t i = 0; i < kept_; ++i) {
      auto from = active_.get(i);
      Candidate stay;
      stay.node = from.node;
      stay.symbol = from.symbol;
      stay.order = i;
      stay.blank = from.total().extend(blank);
      if (from.node) {
        stay.label = from.label.extend(norm.log_probability(row, from.symbol));
      }
      pending_.set(i, stay);
    }
  }

  void shortlist(const Emission& row, const Normalizer& norm, Cut& leaders) {
    Cut tokens(batch_.slice(Shortlist), config_.top);
    for (size_t i = 0; i < config_.classes; ++i) {
      if (i == config_.blank) {
        continue;
      }
      Candidate token;
      token.order = i;
      token.symbol = static_cast<uint32_t>(i);
      token.label = Path{norm.log_probability(row, i)};
      tokens.offer(token);
    }
    // Heap order is sufficient. Distinct new candidates have fixed
    // parent/class tie breaks independent of enumeration order.
    for (size_t i = 0; i < tokens.size(); ++i) {
      Candidate token = tokens.get(i);
      expand(token.symbol, token.label.log, leaders);
    }
  }

  void expand(uint32_t symbol, Total mass, Cut& leaders) {
    for (size_t i = 0; i < kept_; ++i) {
      Candidate from = active_.get(i);
      Path previous = symbol == from.symbol ? from.blank : from.total();
      if (!previous.reachable()) {
        continue;
      }
      Path appended = previous.extend(mass).extend(batch_.prior(from.symbol, symbol));
      size_t child;
      if (edges_.match(active_, i, symbol, child)) {
        auto retained = pending_.get(child);
        retained.label.join(appended);
        pending_.set(child, retained);
      } else {
        // The largest serial is below 2^49 since the beam is
        // limited to 16 bits and class IDs occupy at most 32.
        uint64_t order = config_.beam + static_cast<uint64_t>(i) * config_.classes + symbol;
        leaders.offer({Path{}, appended, from.node, symbol, order, true});
      }
    }
  }

  Status commit(Cut& leaders) {
    leaders.finish();
    if (!leaders.size()) {
      return Status::incomplete;
    }
    for (size_t i = 0; i < kept_; ++i) {
      trie_.deactivate(active_.get(i).node);
    }
    kept_ = 0;
    Path best = leaders.get(0).total();
    for (size_t i = 0; i < leaders.size(); ++i) {
      Candidate item = leaders.get(i);
      Path score = item.total();
      if (!score.valid() || !score.reachable()) {
        return Status::overflow;
      }
      if (config_.threshold && ctc::difference(best.log, score.log).value() > config_.threshold) {
        break;
      }
      if (item.extension) {
        size_t next;
        Status status = trie_.append(item.node, item.symbol, next);
        if (status != Status::ok) {
          return status;
        }
        item.node = next;
        item.extension = false;
      }
      if (trie_.active(item.node)) {
        return Status::malformed;
      }
      trie_.activate(item.node, i);
      active_.set(i, item);
      ++kept_;
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::decode::detail
