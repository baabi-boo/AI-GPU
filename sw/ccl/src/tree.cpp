// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"

namespace aigpu::ccl::detail {
namespace {

// At most two directed adjacency entries per edge of a spanning tree.
// Re-rooting at an arbitrary source or target preserves its physical edges.
struct Tree {
  struct Arc {
    Rank peer;
    Rank next;
  };

  explicit Tree(Rank ranks)
      : size(ranks) {
    std::fill_n(first.begin(), ranks, every_rank);
  }

  void attach(Rank left, Rank right) {
    invariant(left < size && right < size && left != right && edges < size - 1,
              "invalid spanning tree edge");
    const Rank index = 2 * edges++;
    arcs[index] = {right, first[left]};
    arcs[index + 1] = {left, first[right]};
    first[left] = index;
    first[right] = index + 1;
  }

  void heap(const Rank* ranks, Rank count) {
    invariant(count > 0, "empty spanning tree");
    principal = ranks[0];
    for (Rank i = 1; i < count; ++i) {
      attach(ranks[(i - 1) / 2], ranks[i]);
    }
  }

  void orient(Rank root) {
    invariant(edges + 1 == size && root < size, "incomplete spanning tree");
    std::fill_n(parent.begin(), size, every_rank);
    parent[root] = root;
    depth[root] = 0;
    queue[0] = root;
    Rank reached = 1;
    for (Rank cursor = 0; cursor < reached; ++cursor) {
      const Rank rank = queue[cursor];
      for (Rank edge = first[rank]; edge != every_rank; edge = arcs[edge].next) {
        const Rank peer = arcs[edge].peer;
        if (parent[peer] == every_rank) {
          parent[peer] = rank;
          depth[peer] = depth[rank] + 1;
          queue[reached++] = peer;
        }
      }
    }
    invariant(reached == size, "disconnected spanning tree");
    height = depth[queue[size - 1]];
  }

  Rank size;
  Rank principal = every_rank;
  Rank height = 0;
  Rank edges = 0;
  std::array<Arc, 2 * max_ranks> arcs;
  std::array<Rank, max_ranks> first;
  std::array<Rank, max_ranks> parent;
  std::array<Rank, max_ranks> depth;
  std::array<Rank, max_ranks> queue;
};

void trees(const Program& program, std::size_t stripe, Tree& tree) {
  // Reversing the heap ordering exchanges internal ranks and leaves,
  // including for an odd communicator with one spare leaf.
  if ((stripe & 1) == 0) {
    tree.heap(program.order.data(), tree.size);
  } else {
    std::array<Rank, max_ranks> reverse;
    std::reverse_copy(program.order.begin(), program.order.end(), reverse.begin());
    tree.heap(reverse.data(), tree.size);
  }
}

void hierarchy(const Program& program, std::size_t stripe, Tree& tree) {
  const auto& topology = program.routes.topology();
  std::array<Rank, max_ranks> leaders;
  std::bitset<max_ranks> used;
  Rank count = 0;
  // Consecutive stripes rotate representatives to share the inter-device
  // traffic. Members of a device communicate through that representative.
  for (const auto rank : program.order) {
    const auto index = topology.group(rank);
    if (used.test(index)) {
      continue;
    }
    used.set(index);
    const auto& members = topology.groups()[index].members;
    const auto leader = members[stripe % members.size()];
    leaders[count++] = leader;
    for (auto local : members) {
      if (local != leader) {
        tree.attach(local, leader);
      }
    }
  }
  if (stripe & 1) {
    std::reverse(leaders.begin(), leaders.begin() + count);
  }
  tree.heap(leaders.data(), count);
}

} // namespace

void Builder::tree(std::size_t index) {
  const auto& segment = program_.segments[index];
  const auto& block = segment.extent;
  const auto stripe = segment.block + segment.stripe;
  Tree tree(ranks_);
  if (program_.algorithm == Algorithm::double_tree) {
    trees(program_, stripe, tree);
  } else {
    hierarchy(program_, stripe, tree);
  }
  Rank root = block.source;
  if (root == every_rank) {
    root = block.destination == every_rank ? tree.principal : block.destination;
  }
  tree.orient(root);

  std::size_t base = 0;
  if (block.source == every_rank) {
    for (Rank i = ranks_; i > 1; --i) {
      const auto child = tree.queue[i - 1];
      emit(tree.height - tree.depth[child], index, child, tree.parent[child], Action::combine);
    }
    base = tree.height;
  }
  if (block.destination == every_rank) {
    for (Rank i = 1; i < ranks_; ++i) {
      const auto child = tree.queue[i];
      emit(base + tree.depth[child] - 1, index, tree.parent[child], child, Action::copy);
    }
  } else if (block.destination != root) {
    // Only the unique path to the receiver is required. Each relay holds
    // one private slot, so intermediate traffic cannot overwrite user data.
    for (Rank rank = block.destination; rank != root; rank = tree.parent[rank]) {
      emit(base + tree.depth[rank] - 1, index, tree.parent[rank], rank, Action::copy);
    }
  }
}

} // namespace aigpu::ccl::detail
