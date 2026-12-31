// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "select.hpp"

namespace aigpu::moe {

struct alignas(8) Gate {
  Inputs input;
  Workspace output;

  size_t elements() const {
    return output.spec().tokens;
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = output.check();
    if (status != Status::ok) {
      return status;
    }
    status = input.check(output.spec());
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(input.logits) || output.overlaps(input.correction)
        || output.overlaps(input.enabled.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    tensor::Reader logits;
    Status status = tensor::Reader::open(input.logits, logits);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader bias;
    if (!input.correction.absent()) {
      status = tensor::Reader::open(input.correction, bias);
      if (status != Status::ok) {
        return status;
      }
    }
    return records(elements(), workers, worker, metrics, [&](size_t token) {
      return select(token, logits, bias);
    });
  }

private:
  Status probabilities(size_t token, const tensor::Reader& reader, Bid* bids, Token& state) const {
    const auto& spec = output.spec();
    size_t peak = 0;
    for (size_t e = 0; e < spec.experts; ++e) {
      float value;
      Status status = reader.read(token, e, value);
      if (status != Status::ok) {
        return status;
      }
      bids[e].logit = value;
      if (!e || value > state.maximum) {
        state.maximum = value;
        peak = e;
      }
    }
    // Keep the tail separate from one so a near-deterministic gate
    // retains a nonzero z loss after log-sum-exp normalization.
    dnn::Total tail;
    for (size_t e = 0; e < spec.experts; ++e) {
      bids[e].score = exp(bids[e].logit - state.maximum);
      if (e != peak) {
        tail.add(bids[e].score);
      }
    }
    state.inverse = 1 / (1 + tail.value());
    state.log_mass = log1p(tail.value());
    dnn::Total total;
    for (size_t e = 0; e < spec.experts; ++e) {
      double score = spec.scoring == Scoring::sigmoid
                       ? sigmoid(bids[e].logit) : bids[e].score * state.inverse;
      bids[e].score = score;
      total.add(score);
    }
    // The load objective uses a distribution even for independent
    // sigmoids. Reject an all-underflow row before dividing by its sum.
    state.normalizer = total.value();
    if (!(state.normalizer > 0)) {
      return Status::rejected;
    }
    dnn::Total entropy;
    for (size_t e = 0; e < spec.experts; ++e) {
      double p = bids[e].score / state.normalizer;
      if (p) {
        entropy.add(-p * log(p));
      }
    }
    state.entropy = entropy.value();
    return Status::ok;
  }

  Status group(size_t g, const Bid* bids, const tensor::Reader& bias, detail::Best* experts,
               double& priority) const {
    const auto& spec = output.spec();
    size_t first = g * spec.group_width();
    detail::Pair pair;
    for (size_t e = first; e < first + spec.group_width(); ++e) {
      double score = bids[e].score;
      if (spec.grouping == Grouping::corrected_pair) {
        float correction;
        Status status = bias.read(0, e, correction);
        if (status != Status::ok) {
          return status;
        }
        score += correction;
      }
      if (experts) {
        experts->add(score, e);
      } else {
        pair.add(score);
      }
    }
    if (!experts) {
      priority = spec.grouping == Grouping::corrected_pair ? pair.first + pair.second : pair.first;
    }
    return Status::ok;
  }

  Status rank(const Bid* bids, const tensor::Reader& bias, Candidate* candidates) const {
    const auto& spec = output.spec();
    Candidate* groups = candidates + spec.top;
    bool restricted = spec.groups != spec.selected_groups;
    double priority = 0;
    if (restricted) {
      detail::Best selected(groups, spec.selected_groups);
      for (size_t g = 0; g < spec.groups; ++g) {
        Status status = group(g, bids, bias, nullptr, priority);
        if (status != Status::ok) {
          return status;
        }
        selected.add(priority, g);
      }
      Status status = selected.finish();
      if (status != Status::ok) {
        return status;
      }
    }
    detail::Best experts(candidates, spec.top);
    for (size_t i = 0; i < spec.selected_groups; ++i) {
      size_t g = restricted ? groups[i].index : i;
      Status status = group(g, bids, bias, &experts, priority);
      if (status != Status::ok) {
        return status;
      }
    }
    return experts.finish();
  }

  Status select(size_t token, const tensor::Reader& logits, const tensor::Reader& bias) const {
    const auto& spec = output.spec();
    bool active;
    Status status = input.active(token, active);
    if (status != Status::ok) {
      return status;
    }
    Token state{spec.epoch, static_cast<uint32_t>(token), uint32_t(active)};
    Bid* bids = output.tape.bids.as<Bid>().data + token * spec.experts;
    for (size_t e = 0; e < spec.experts; ++e) {
      bids[e] = {};
    }
    if (active) {
      status = probabilities(token, logits, bids, state);
      if (status != Status::ok) {
        return status;
      }
      Candidate* top = output.candidates.as<Candidate>().data + token * spec.heap_slots();
      status = rank(bids, bias, top);
      if (status != Status::ok) {
        return status;
      }
      dnn::Total selected;
      for (uint32_t i = 0; i < spec.top; ++i) {
        auto& bid = bids[top[i].index];
        bid.choice = i;
        selected.add(bid.score);
      }
      state.selected = selected.value();
      if (spec.normalize == Normalize::selected && !(state.selected > 0)) {
        return Status::rejected;
      }
    }
    output.tape.states.as<Token>()[token] = state;
    return Status::ok;
  }
};

using GateLaunch = tensor::Launch<Gate>;

} // namespace aigpu::moe
