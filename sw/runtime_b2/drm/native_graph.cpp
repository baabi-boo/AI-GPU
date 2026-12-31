// SPDX-License-Identifier: Apache-2.0
#include "native.hpp"

namespace aigpu::b2::drm {

StagedTransfer::StagedTransfer(std::shared_ptr<const impl::TransferState> state)
  : state_(std::move(state)) {
}

TransferInfo StagedTransfer::info() const {
  return impl::valid(state_, "empty DRM staged transfer")->info;
}

Piece StagedTransfer::piece(std::size_t index) const {
  const auto& plan = *impl::valid(state_, "empty DRM staged transfer");
  impl::require(index < plan.commands.size(), Code::out_of_range, "DRM transfer piece out of range");
  return plan.commands[index].piece;
}

TransferNodes StagedTransfer::append(Graph& graph, const std::vector<Node>& after) const {
  const auto& plan = *impl::valid(state_, "empty DRM staged transfer");
  impl::require(plan.commands.size() <= (detail::max_nodes - graph.size()) / 2, Code::out_of_range,
                "DRM staged transfer exceeds available graph nodes");
  TransferNodes nodes;
  nodes.reads.reserve(plan.commands.size());
  nodes.writes.reserve(plan.commands.size());
  std::vector<Node> before_read = after;
  std::vector<Node> before_write;
  before_read.reserve(2);
  before_write.reserve(2);
  for (std::size_t i = 0; i < plan.commands.size(); ++i) {
    const auto& pair = plan.commands[i];
    if (i) {
      before_read.clear();
      before_read.push_back(nodes.reads.back());
      if (i >= plan.info.slots) {
        // The previous upload must finish before the next download
        // replaces the bytes in this particular slot.
        before_read.push_back(nodes.writes[i - plan.info.slots]);
      }
    }
    auto source = graph.add(pair.read, before_read);
    before_write.clear();
    before_write.push_back(source);
    if (i) {
      before_write.push_back(nodes.writes.back());
    }
    auto destination = graph.add(pair.write, before_write);
    nodes.reads.push_back(source);
    nodes.writes.push_back(destination);
  }
  nodes.completion = nodes.writes.back();
  return nodes;
}

Executable StagedTransfer::compile() const {
  Graph graph;
  append(graph);
  return graph.instantiate();
}

} // namespace aigpu::b2::drm
