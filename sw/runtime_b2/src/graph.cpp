// SPDX-License-Identifier: Apache-2.0
#include "graph_internal.hpp"

#include <bitset>
#include <sstream>

namespace aigpu::b2::detail {

Recipe::Recipe()
    : identity(std::make_shared<Identity>()) {}

Node Recipe::node(std::size_t index) const {
  return NodeAccess::node(identity, index);
}

std::size_t Recipe::index(Node node) const {
  return NodeAccess::index(node, identity, declarations.size());
}

std::vector<Node> Recipe::nodes(const std::vector<std::size_t>& indices) const {
  std::vector<Node> result;
  result.reserve(indices.size());
  for (auto i : indices) {
    result.push_back(node(i));
  }
  return result;
}

Node Recipe::add(Command command, const std::vector<Node>& after) {
  require(declarations.size() < max_nodes, Code::out_of_range, "graph node capacity");
  require(after.size() <= max_edges - edges, Code::out_of_range, "graph dependency capacity");
  const auto count = command.uses().size() + Access::definition(command)->dynamic.size();
  require(count <= max_uses - uses, Code::out_of_range, "graph argument capacity");
  require(command.kind() != Kind::retire && command.kind() != Kind::download,
          Code::invalid_argument, "command cannot be replayed");
  std::vector<std::size_t> dependencies;
  dependencies.reserve(after.size());
  for (auto predecessor : after) {
    dependencies.push_back(index(predecessor));
  }
  std::sort(dependencies.begin(), dependencies.end());
  require(std::adjacent_find(dependencies.begin(), dependencies.end()) == dependencies.end(),
          Code::invalid_argument, "duplicate graph dependency");
  declarations.push_back({std::move(command), std::move(dependencies)});
  edges += after.size();
  uses += count;
  return node(declarations.size() - 1);
}

void Recipe::connect(Node before, Node after) {
  const auto source = index(before);
  const auto target = index(after);
  require(source != target, Code::invalid_argument, "self dependency");
  require(edges < max_edges, Code::out_of_range, "graph dependency capacity");
  auto& incoming = declarations[target].dependencies;
  auto it = std::lower_bound(incoming.begin(), incoming.end(), source);
  require(it == incoming.end() || *it != source, Code::invalid_argument, "edge already present");
  incoming.insert(it, source);
  ++edges;
}

void Recipe::disconnect(Node before, Node after) {
  const auto source = index(before);
  auto& incoming = declarations[index(after)].dependencies;
  auto it = std::lower_bound(incoming.begin(), incoming.end(), source);
  require(it != incoming.end() && *it == source, Code::invalid_argument, "edge not present");
  incoming.erase(it);
  --edges;
}

void Recipe::patch(std::vector<Patch> changes) {
  require(!changes.empty(), Code::invalid_argument, "empty update");
  std::bitset<max_nodes> patched;
  for (auto& change : changes) {
    const auto id = index(change.node);
    require(!patched.test(id), Code::invalid_argument, "node updated more than once");
    auto& original = declarations[id].command;
    require(original.kind() == change.command.kind(), Code::invalid_argument, "node kind changed");
    const auto& old_definition = *Access::definition(original);
    const auto& new_definition = *Access::definition(change.command);
    require(old_definition.domain.owner == new_definition.domain.owner,
            Code::wrong_context, "updated command belongs to another domain");
    require(old_definition.domain.write == new_definition.domain.write
            && old_definition.dynamic == new_definition.dynamic,
            Code::invalid_argument, "dynamic command access changed");
    const auto& old = original.uses();
    const auto& next = change.command.uses();
    require(old.size() == next.size(), Code::invalid_argument, "node arity changed");
    for (std::size_t i = 0; i < old.size(); ++i) {
      require(old[i].mode == next[i].mode && old[i].buffer.size() == next[i].buffer.size(),
              Code::invalid_argument, "argument mode or extent changed");
      require(Access::owner(old[i].buffer)->pool == Access::owner(next[i].buffer)->pool,
              Code::wrong_context, "updated argument belongs to another context");
    }
    original = std::move(change.command);
    patched.set(id);
  }
}

RunMap::RunMap(const Recipe& recipe, std::uint64_t generation)
    : identity(recipe.identity)
    , generation(generation)
    , positions(recipe.declarations.size()) {}

std::size_t RunMap::step(Node node) const {
  return positions[NodeAccess::index(node, identity, positions.size())];
}

Program::Program(std::shared_ptr<const Plan> initial)
    : plan_(std::move(initial)) {}

std::shared_ptr<const Plan> Program::snapshot() const {
  std::lock_guard<std::mutex> lock(mutex_);
  return plan_;
}

std::uint64_t Program::update(std::uint64_t expected, std::vector<Patch> changes) {
  auto old = snapshot();
  require(old->info.generation == expected, Code::busy, "stale graph generation");
  require(expected < std::numeric_limits<std::uint64_t>::max(),
          Code::out_of_range, "graph generation space exhausted");
  auto recipe = old->recipe;
  recipe.patch(std::move(changes));
  auto next = std::make_shared<Plan>(std::move(recipe), old->options, expected + 1);
  require(old->steps.size() == next->steps.size(),
          Code::invalid_argument, "graph update changes completion topology");
  for (std::size_t i = 0; i < old->steps.size(); ++i) {
    require(old->steps[i].predecessors == next->steps[i].predecessors,
            Code::invalid_argument, "graph update changes ordering");
  }
  std::lock_guard<std::mutex> lock(mutex_);
  require(old == plan_, Code::busy, "concurrent graph update");
  plan_ = std::move(next);
  return expected + 1;
}

static std::string quote_label(std::string_view input) {
  std::string text;
  constexpr char digits[] = "0123456789abcdef";
  for (unsigned char byte : input) {
    if (byte < 32 || byte > 126) {
      text += "\\\\x";
      text.push_back(digits[byte >> 4]);
      text.push_back(digits[byte & 15]);
    } else {
      if (byte == '"' || byte == '\\') {
        text.push_back('\\');
      }
      text.push_back(static_cast<char>(byte));
    }
  }
  return text;
}

static std::string render(const GraphInfo& info) {
  std::ostringstream stream;
  stream << "digraph commands {\n  rankdir=LR;\n";
  for (const auto& node : info.nodes) {
    stream << "  n" << node.node.index() << " [label=\"" << quote_label(node.label)
           << "\\n" << name(node.kind) << "\",shape=box";
    if (node.critical) {
      stream << ",penwidth=2";
    }
    stream << "];\n";
  }
  for (const auto& node : info.nodes) {
    for (auto before : node.predecessors) {
      stream << "  n" << before.index() << " -> n" << node.node.index();
      if (std::find(node.inferred.begin(), node.inferred.end(), before) != node.inferred.end()) {
        stream << " [style=dashed]";
      }
      stream << ";\n";
    }
  }
  stream << "}\n";
  return stream.str();
}

} // namespace aigpu::b2::detail

namespace aigpu::b2 {

Node::Node(std::shared_ptr<const detail::Identity> identity, std::size_t index)
    : identity_(std::move(identity))
    , index_(index) {}

bool Node::valid() const noexcept {
  return identity_ != nullptr;
}

std::size_t Node::index() const {
  detail::require(valid(), Code::invalid_handle, "empty graph node");
  return index_;
}

bool Node::operator==(const Node& other) const noexcept {
  return identity_ == other.identity_ && index_ == other.index_;
}

bool Node::operator!=(const Node& other) const noexcept {
  return !(*this == other);
}

Graph::Graph()
    : recipe_(std::make_unique<detail::Recipe>()) {}

Graph::Graph(Graph&&) noexcept = default;
Graph& Graph::operator=(Graph&&) noexcept = default;
Graph::~Graph() = default;

detail::Recipe& Graph::checked() const {
  detail::require(recipe_ != nullptr, Code::invalid_handle, "empty graph handle");
  return *recipe_;
}

Node Graph::add(Command command, const std::vector<Node>& after) {
  return checked().add(std::move(command), after);
}

void Graph::connect(Node before, Node after) {
  checked().connect(before, after);
}

void Graph::disconnect(Node before, Node after) {
  checked().disconnect(before, after);
}

std::size_t Graph::size() const {
  return checked().declarations.size();
}

Command Graph::command(Node node) const {
  auto& recipe = checked();
  return recipe.declarations[recipe.index(node)].command;
}

std::vector<Node> Graph::predecessors(Node node) const {
  auto& recipe = checked();
  return recipe.nodes(recipe.declarations[recipe.index(node)].dependencies);
}

Executable Graph::instantiate(const GraphOptions& options) const {
  auto plan = std::make_shared<detail::Plan>(checked(), options, 1);
  return Executable(std::make_shared<detail::Program>(std::move(plan)));
}

Executable::Executable(std::shared_ptr<detail::Program> program)
    : program_(std::move(program)) {}

detail::Program& Executable::checked() const {
  detail::require(program_ != nullptr, Code::invalid_handle, "empty executable handle");
  return *program_;
}

std::uint64_t Executable::generation() const {
  return checked().snapshot()->info.generation;
}

GraphInfo Executable::info() const {
  return checked().snapshot()->info;
}

std::string Executable::dot() const {
  return detail::render(checked().snapshot()->info);
}

Executable Executable::fork() const {
  return Executable(std::make_shared<detail::Program>(checked().snapshot()));
}

std::uint64_t Executable::update(std::uint64_t expected_generation,
                                 std::vector<Patch> changes) const {
  return checked().update(expected_generation, std::move(changes));
}

GraphRun Executable::launch(const Stream& stream, const std::vector<Ticket>& after) const {
  auto plan = checked().snapshot();
  auto tickets = detail::submit_batch(stream, plan->steps, after);
  return GraphRun(plan->mapping, std::move(tickets));
}

GraphRun::GraphRun(std::shared_ptr<const detail::RunMap> map, std::vector<Ticket> tickets) noexcept
    : map_(std::move(map))
    , tickets_(std::move(tickets)) {}

std::uint64_t GraphRun::generation() const {
  detail::require(map_ != nullptr, Code::invalid_handle, "empty launch handle");
  return map_->generation;
}

Ticket GraphRun::ticket(Node node) const {
  detail::require(map_ != nullptr, Code::invalid_handle, "empty launch handle");
  return tickets_[map_->step(node)];
}

Ticket GraphRun::completion() const {
  detail::require(map_ != nullptr, Code::invalid_handle, "empty launch handle");
  return tickets_.back();
}

Completion GraphRun::wait() const {
  return completion().wait();
}

std::size_t GraphRun::cancel_pending() const {
  detail::require(map_ != nullptr, Code::invalid_handle, "empty launch handle");
  std::size_t count = 0;
  for (std::size_t step = 0; step < map_->positions.size(); ++step) {
    count += tickets_[step].cancel();
  }
  return count;
}

} // namespace aigpu::b2
