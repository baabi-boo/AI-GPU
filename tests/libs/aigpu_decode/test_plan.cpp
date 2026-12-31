// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/decode/runner.hpp"
#include "check.hpp"

#include <algorithm>
#include <random>
#include <string>
#include <vector>

namespace {

using namespace aigpu::dnn::decode;
using aigpu::kernels::Status;

Model model() {
  Model m;
  m.config = {2, 31, 8, 0, 2, AIGPU_CTC_LOGITS, AIGPU_DECODE_PREFIX,
              AIGPU_DECODE_TIMESTAMPS, 24, 4, 3, 5, .75f, 3, -.25f, 4};
  return m;
}

void ranking() {
  std::mt19937 generator(115);
  for (size_t width = 1; width <= 30; ++width) {
    for (size_t available = 0; available <= 65; ++available) {
      std::vector<double> heap(width * Model::candidate_words);
      detail::Cut cut(heap.data(), width);
      std::vector<detail::Candidate> all;
      for (size_t i = 0; i < available; ++i) {
        detail::Candidate item;
        item.order = i;
        item.symbol = static_cast<uint32_t>(i);
        item.blank = Path{{double(generator() % 10), 0}};
        if (i % 2) {
          item.label = Path{{double(generator() % 10), 0}};
        }
        all.push_back(item);
        cut.offer(item);
      }
      cut.finish();
      std::stable_sort(all.begin(), all.end(), [](const auto& a, const auto& b) {
        return a.total().log.value() > b.total().log.value();
      });
      REQUIRE(cut.size() == std::min(available, width));
      for (size_t j = 0; j < cut.size(); ++j) {
        REQUIRE(cut.get(j).order == all[j].order);
        REQUIRE(cut.get(j).symbol == all[j].symbol);
      }
    }
  }
}

void trie() {
  double nodes[Model::node_words * 5];
  detail::TrieTable trie(nodes, 5, 8);
  size_t a, b, aa, ab;
  REQUIRE(trie.append(0, 0, a) == Status::ok);
  REQUIRE(trie.append(0, 1, b) == Status::ok);
  REQUIRE(trie.append(a, 0, aa) == Status::ok);
  REQUIRE(trie.append(a, 1, ab) == Status::ok);
  REQUIRE(trie.parent(ab) == a && trie.length(a) == 1 && trie.last(ab) == 1);
  size_t duplicate = 0;
  REQUIRE(trie.append(a, 0, duplicate) == Status::ok && duplicate == aa);
  REQUIRE(trie.append(ab, 1, duplicate) == Status::insufficient_storage);
  REQUIRE(trie.append(9, 1, duplicate) == Status::invalid_argument);
  double buffer[4*Model::candidate_words], links[8];
  detail::Table active{buffer};
  for (size_t i = 0; i < 4; ++i) {
    size_t node = i == 0 ? ab : i == 1 ? a : i == 2 ? aa : b;
    detail::Candidate item;
    item.node = node;
    item.symbol = trie.last(node);
    trie.activate(node, i);
    active.set(i, item);
  }
  detail::ActiveEdges edges(links);
  edges.build(trie, active, 4);
  size_t child;
  REQUIRE(edges.match(active, 1, 1, child) && child == 0);
  REQUIRE(edges.match(active, 1, 0, child) && child == 2);
  REQUIRE(!edges.match(active, 0, 0, child));
  trie.deactivate(a);
  edges.build(trie, active, 4);
  REQUIRE(!edges.match(active, 1, 0, child));
  double record[3], labels[2];
  detail::Transcript text{record, labels};
  REQUIRE(trie.extract(ab, 1, text, {}) == Status::invalid_argument);
  REQUIRE(trie.extract(ab, 2, text, {-4, 0}) == Status::ok);
  REQUIRE(text.at(0) == 0 && text.at(1) == 1);
  bool valid;
  size_t n;
  aigpu::dnn::Total score;
  auto m = model();
  REQUIRE(text.read(2, m.config, valid, n, score) == Status::ok);
  REQUIRE(valid && n == 2 && score.value() == -4);
  labels[1] = m.config.blank;
  REQUIRE(text.read(2, m.config, valid, n, score) == Status::malformed);
  text.discard();
  REQUIRE(text.read(2, m.config, valid, n, score) == Status::ok && !valid);
}

void storage() {
  Model m = model();
  Sizes n;
  REQUIRE(Bridge::requirements(m.config, n).success());
  REQUIRE(n.trie_nodes == 1 + 24*31 && n.states == 63);
  REQUIRE(n.checkpoint_rows == 7);
  REQUIRE(n.traceback_bytes == 2*63*(7*2+8+5)*8);
  REQUIRE(n.workspace_bytes == n.traceback_bytes + n.candidate_bytes + n.search_bytes);
  REQUIRE(n.row_elements == 8 && n.path_elements == 248);
  REQUIRE(n.staging_bytes == detail::Write::elements(m)*4);
  m.config.stride = 1;
  Sizes full;
  REQUIRE(Bridge::requirements(m.config, full).success());
  REQUIRE(full.traceback_bytes > 2*n.traceback_bytes);
  REQUIRE(full.candidate_bytes == n.candidate_bytes && full.search_bytes == n.search_bytes);
  m.config.paths = 1;
  Sizes single;
  REQUIRE(Bridge::requirements(m.config, single).success());
  REQUIRE(single.traceback_bytes == full.traceback_bytes && single.search_bytes == full.search_bytes);
  m.config.flags = 0;
  m.config.stride = 0;
  Sizes plain;
  REQUIRE(Bridge::requirements(m.config, plain).success());
  REQUIRE(!plain.states && !plain.traceback_bytes);
  REQUIRE(plain.candidate_bytes < single.candidate_bytes);
  m.config.top = m.config.beam = 0;
  m.config.threshold = m.config.bonus = 0;
  m.config.method = AIGPU_DECODE_GREEDY;
  REQUIRE(Bridge::requirements(m.config, plain).success());
  REQUIRE(!plain.trie_nodes && !plain.search_bytes);
  m.config.method = AIGPU_DECODE_FORCED;
  m.config.targets = 3;
  m.config.flags = AIGPU_DECODE_TIMESTAMPS | AIGPU_DECODE_WINDOWS;
  m.config.stride = 5;
  REQUIRE(Bridge::requirements(m.config, plain).success());
  REQUIRE(plain.states == 7 && plain.target_elements == 6);
}

void guards() {
  auto reject = [](auto edit) {
    Model m = model();
    edit(m.config);
    Plan plan;
    REQUIRE(Plan::describe(m, plan) != Status::ok && !plan.ready());
  };
  reject([](Config& c) { c.batches = 0; });
  reject([](Config& c) { c.tokens = 0; });
  reject([](Config& c) { c.classes = 0; });
  reject([](Config& c) { c.blank = c.classes; });
  reject([](Config& c) { c.method = 3; });
  reject([](Config& c) { c.method = AIGPU_DECODE_GREEDY; });
  reject([](Config& c) { c.kind = AIGPU_CTC_PROJECTED; });
  reject([](Config& c) { c.kind = AIGPU_CTC_LOG_PROBS; });
  reject([](Config& c) { c.flags |= AIGPU_DECODE_WINDOWS; });
  reject([](Config& c) { c.flags |= AIGPU_DECODE_ALLOW_MISSING; });
  reject([](Config& c) { c.flags |= 32; });
  reject([](Config& c) { c.targets = 1; });
  reject([](Config& c) { c.flags = 0; });
  reject([](Config& c) { c.stride = 0; });
  reject([](Config& c) { c.stride = c.tokens + 1; });
  reject([](Config& c) { c.top = c.classes; });
  reject([](Config& c) { c.paths = c.beam + 1; });
  reject([](Config& c) { c.beam = 65536; });
  reject([](Config& c) { c.threshold = -1; });
  reject([](Config& c) { c.bonus = std::numeric_limits<float>::infinity(); });
  reject([](Config& c) { c.tokens = c.batches = UINT32_MAX; });
  reject([](Config& c) { c.classes = UINT32_MAX; c.flags |= AIGPU_DECODE_TRANSITION; });
  reject([](Config& c) { c.tokens = c.stride = UINT32_MAX; });
}

} // namespace

int main() {
  ranking();
  trie();
  storage();
  guards();
  return check::done("CTC beam heap order, active edges, trie interning and traceback storage");
}
