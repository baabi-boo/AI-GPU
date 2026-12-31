// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "aigpu_moe/routing.hpp"
#include "aigpu_moe/storage.hpp"
#include "tensor_fixture.hpp"

#include <algorithm>
#include <numeric>

namespace moe_test {

using namespace tensor_fixture;
namespace m = aigpu::moe;
using m::Spec;
using m::Scoring;
using m::Grouping;
using m::Priority;
using m::Normalize;
using t::Tensor;
using t::Metrics;

constexpr Layout rows = Layout::row_major;
constexpr Layout columns = Layout::column_major;

struct Reference {
  Spec spec;
  std::vector<uint32_t> choices;
  std::vector<double> probabilities;
  std::vector<double> weights;
  std::vector<uint32_t> positions;
  std::vector<uint32_t> offsets;
  std::vector<uint32_t> owners;
  std::vector<uint32_t> loads;
  std::vector<uint32_t> admitted;
  uint32_t active = 0;
  uint32_t accepted = 0;
  double balance = 0;
  double z = 0;
  double entropy = 0;

  explicit Reference(Spec spec)
      : spec(spec),
        choices(spec.assignments(), m::none), probabilities(spec.scores()), weights(spec.assignments()),
        positions(spec.assignments(), m::none), offsets(spec.experts + 1), owners(spec.rows(), m::none),
        loads(spec.experts), admitted(spec.experts) {}

  template <typename Number>
  void compute(const std::vector<Number>& logits, const std::vector<float>& correction,
               const std::vector<uint8_t>& enabled) {
    size_t e = spec.experts;
    std::vector<double> sums(e);
    std::vector<std::vector<size_t>> admissions(e);
    for (size_t token = 0; token < spec.tokens; ++token) {
      if (!enabled.empty() && !enabled[token]) {
        continue;
      }
      ++active;
      auto first = logits.begin() + token * e;
      double peak = *std::max_element(first, first + e);
      double mass = 0;
      for (size_t i = 0; i < e; ++i) {
        mass += std::exp(double(first[i]) - peak);
      }
      z += std::pow(peak + std::log(mass), 2);
      std::vector<double> rank(e);
      double norm = 0;
      for (size_t i = 0; i < e; ++i) {
        double p = spec.scoring == Scoring::sigmoid
                   ? 1.0 / (1.0 + std::exp(-double(first[i])))
                   : std::exp(double(first[i]) - peak) / mass;
        probabilities[token * e + i] = p;
        norm += p;
        rank[i] = p + (correction.empty() ? 0.0 : correction[i]);
      }
      for (size_t i = 0; i < e; ++i) {
        double p = probabilities[token * e + i] / norm;
        sums[i] += p;
        if (p) {
          entropy -= p * std::log(p);
        }
      }
      auto selected = choose(rank, !correction.empty());
      for (size_t k = 0; k < spec.top; ++k) {
        uint32_t expert = selected[k];
        size_t slot = token * spec.top + k;
        choices[slot] = expert;
        admissions[expert].push_back(slot);
        ++loads[expert];
      }
    }
    for (size_t i = 0; i < e; ++i) {
      balance += loads[i] * sums[i];
      auto& list = admissions[i];
      std::stable_sort(list.begin(), list.end(), [&](size_t a, size_t b) {
        if (spec.priority == Priority::probability) {
          return score(a) > score(b);
        }
        if (spec.priority == Priority::choice) {
          return a % spec.top < b % spec.top;
        }
        return a < b;
      });
      if (spec.capacity && list.size() > spec.capacity) {
        list.resize(spec.capacity);
      }
      uint32_t end = offsets[i];
      for (size_t slot : list) {
        positions[slot] = end;
        owners.at(end++) = slot;
        ++accepted;
        ++admitted[i];
      }
      while (end % spec.alignment) {
        ++end;
      }
      offsets[i + 1] = end;
    }
    if (active) {
      balance *= double(e) / active / active / spec.top;
      z /= active;
      entropy /= active;
    }
    for (size_t token = 0; token < spec.tokens; ++token) {
      if (!enabled.empty() && !enabled[token]) {
        continue;
      }
      double norm = 0;
      for (size_t k = 0; k < spec.top; ++k) {
        size_t slot = token * spec.top + k;
        if (positions[slot] != m::none || spec.normalize == Normalize::selected) {
          norm += score(slot);
        }
      }
      for (size_t k = 0; k < spec.top; ++k) {
        size_t slot = token * spec.top + k;
        if (positions[slot] != m::none) {
          weights[slot] = spec.scale * score(slot) / (spec.normalize == Normalize::off ? 1 : norm);
        }
      }
    }
  }

  double score(size_t slot) const {
    return probabilities[(slot / spec.top) * spec.experts + choices[slot]];
  }

  std::vector<uint32_t> choose(const std::vector<double>& scores, bool pairs) const {
    std::vector<double> priority;
    std::vector<uint32_t> groups;
    size_t width = spec.experts / spec.groups;
    for (size_t g = 0; g < spec.groups; ++g) {
      groups.push_back(g);
      auto begin = scores.begin() + g * width;
      std::vector<double> local(begin, begin + width);
      std::sort(local.rbegin(), local.rend());
      priority.push_back(local[0] + (pairs ? local[1] : 0.0));
    }
    std::stable_sort(groups.begin(), groups.end(), [&](size_t a, size_t b) {
      return priority[a] > priority[b];
    });
    groups.resize(spec.selected_groups);
    std::vector<uint32_t> eligible;
    for (size_t i = 0; i < spec.experts; ++i) {
      if (std::find(groups.begin(), groups.end(), i / width) != groups.end()) {
        eligible.push_back(i);
      }
    }
    std::stable_sort(eligible.begin(), eligible.end(), [&](size_t a, size_t b) {
      return scores[a] > scores[b];
    });
    eligible.resize(spec.top);
    return eligible;
  }

  void compare(m::Map map) const {
    REQUIRE(map.check() == Status::ok);
    const auto& summary = map.summary.as<const m::Summary>()[0];
    REQUIRE(summary.active == active && summary.accepted == accepted);
    REQUIRE(summary.padded == offsets.back() && summary.dropped() == active * spec.top - accepted);
    REQUIRE(summary.peak == *std::max_element(loads.begin(), loads.end()));
    double load = active ? double(summary.peak) * spec.experts / (active * spec.top) : 0;
    NEAR(summary.imbalance(spec.experts), load, 0, 0);
    double ratio = active ? 1 - double(accepted) / (active * spec.top) : 0;
    NEAR(summary.drop_fraction(), ratio, 1e-15, 0);
    NEAR(summary.z_loss, z, 1e-12, 1e-10);
    NEAR(summary.balance, balance, 1e-12, 1e-10);
    NEAR(summary.entropy, entropy, 1e-12, 1e-10);
    m::Reader reader;
    REQUIRE(m::Reader::open(map, reader) == Status::ok);
    for (size_t i = 0; i < spec.experts; ++i) {
      m::Range range;
      REQUIRE(reader.range(i, range) == Status::ok);
      REQUIRE(range.count == admitted[i] && range.first == offsets[i]);
      REQUIRE(range.end() == offsets[i + 1]);
    }
    for (size_t slot = 0; slot < weights.size(); ++slot) {
      m::Assignment item;
      REQUIRE(reader.lookup(slot / spec.top, slot % spec.top, item) == Status::ok);
      REQUIRE(item.expert == choices[slot] && item.row == positions[slot]);
      NEAR(item.weight, weights[slot], 1e-7, 1e-6);
    }
    for (size_t i = 0; i < owners.size(); ++i) {
      m::Row row;
      float weight;
      REQUIRE(reader.owner(i, row, weight) == Status::ok);
      if (owners[i] == m::none) {
        REQUIRE(row.padding() && !weight);
      } else {
        REQUIRE(row.token == owners[i] / spec.top && row.rank == owners[i] % spec.top);
        REQUIRE(row.expert == choices[owners[i]]);
        NEAR(weight, weights[owners[i]], 5e-7, 1e-6);
      }
    }
  }
};

struct Problem {
  Spec spec;
  std::vector<float> logits;
  std::vector<float> correction;
  std::vector<uint8_t> enabled;

  explicit Problem(Spec spec, unsigned seed = 5)
      : spec(spec), logits(signal(spec.scores(), seed)) {
    for (size_t i = 0; i < logits.size(); ++i) {
      logits[i] = logits[i] / 7 + float(i % 79) * .001f;
    }
    if (spec.grouping == Grouping::corrected_pair) {
      correction = signal(spec.experts, 72 + seed);
      for (auto& value : correction) {
        value /= 50;
      }
    }
  }

  Reference reference() const {
    Reference result(spec);
    result.compute(logits, correction, enabled);
    return result;
  }

  m::Inputs inputs() {
    m::Inputs result;
    REQUIRE(Tensor::input(input(logits, spec.tokens, spec.experts), result.logits) == Status::ok);
    if (!correction.empty()) {
      REQUIRE(Tensor::input(input(correction, 1, spec.experts), result.correction) == Status::ok);
    }
    result.enabled = location(enabled);
    return result;
  }

  m::Workspace solve(m::HostStorage& storage, size_t workers = 13, bool audit = true) {
    m::Plan plan;
    REQUIRE(m::Plan::build(spec, SIZE_MAX, plan) == Status::ok);
    REQUIRE(storage.allocate(plan) == Status::ok);
    m::Host host{workers};
    m::Routing route{inputs(), storage.workspace()};
    auto report = route.run(host, audit);
    if (!report.success()) {
      std::fprintf(stderr, "route failed at phase %u (%s)\n", unsigned(report.phase),
                   describe(report.status));
    }
    REQUIRE(report.success() && report.launches == (audit ? 6 : 5));
    return storage.workspace();
  }
};

inline Problem example() {
  Spec spec{6, 8, 3, 4, 2, 2, 4, 1.75f, Scoring::sigmoid, Grouping::corrected_pair,
            Normalize::selected, Priority::probability};
  Problem result(spec);
  result.enabled = {1, 0, 1, 1, 1, 1};
  return result;
}

} // namespace moe_test
