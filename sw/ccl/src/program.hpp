// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/plan.hpp>
#include "number.hpp"

#include <array>
#include <bitset>

namespace aigpu::ccl::detail {

constexpr std::size_t segment_capacity = 262144;
constexpr std::size_t transfer_capacity = 2097152;
constexpr std::size_t route_capacity = 8388608;

struct Program {
  Program(Algorithm algorithm, Options options, Layout layout, Routes routes, std::vector<Rank> order)
      : algorithm(algorithm)
      , options(options)
      , layout(std::move(layout))
      , routes(std::move(routes))
      , order(std::move(order)) {}

  Algorithm algorithm;
  Options options;
  Layout layout;
  Routes routes;
  std::vector<Rank> order;
  std::vector<Segment> segments;
  std::vector<Transfer> transfers;
  std::vector<Round> rounds;
  std::vector<LinkStats> links;
  std::vector<LocalPlan> local;
  Estimate estimate;
  std::vector<Candidate> candidates;
};

class Builder final {
public:
  explicit Builder(Program& program);
  void build();

private:
  void split();
  void stripe(const Block& block, std::size_t index, std::size_t pieces);
  void generate();
  void group_rounds();
  void project();

  void ring(std::size_t index);
  void tree(std::size_t index);
  void pairwise(std::size_t index);
  void emit(std::size_t round, std::size_t segment, Rank source, Rank destination, Action action);
  Rank successor(Rank rank) const;
  std::size_t distance(Rank source, Rank destination) const;

  Program& program_;
  const Rank ranks_;
  const std::size_t width_;
  const std::size_t wire_width_;
  std::vector<Rank> positions_;
};

void measure(Program& program);
void audit(const Program& program);

inline bool includes(Rank owner, Rank peer) {
  return owner == every_rank || owner == peer;
}

inline std::size_t wire_width(const Request& request) {
  return reduces(request.operation) ? accumulator_bytes : element_bytes(request.type);
}

} // namespace aigpu::ccl::detail
