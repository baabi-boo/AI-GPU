// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <array>
#include <condition_variable>
#include <cstdio>
#include <cstring>
#include <list>
#include <thread>

namespace aigpu::b2::detail {

using Clock = std::chrono::steady_clock;
using Duration = std::chrono::nanoseconds;

thread_local bool worker_thread = false;

static std::uint64_t next_context_id() {
  static std::atomic<std::uint64_t> last{0};
  auto id = last.load(std::memory_order_relaxed);
  for (;;) {
    require(id != std::numeric_limits<std::uint64_t>::max(),
            Code::out_of_range, "context identity space exhausted");
    if (last.compare_exchange_weak(id, id + 1, std::memory_order_relaxed)) {
      return id + 1;
    }
  }
}

static std::uint64_t timestamp() noexcept {
  return std::chrono::duration_cast<Duration>(Clock::now().time_since_epoch()).count();
}

static Clock::time_point deadline(Duration timeout) {
  require(timeout >= Duration::zero(), Code::invalid_argument, "negative timeout");
  const auto now = Clock::now();
  if (timeout >= Clock::time_point::max() - now) {
    return Clock::time_point::max();
  }
  return now + timeout;
}

static constexpr Completion success{Code::success, Code::success, 0};

struct Result {
  Completion completion = success;
  std::uint64_t origin_context = 0;
  std::array<char, 256> message{};

  void dependency(Completion previous, std::uint64_t context, bool peer) noexcept {
    completion = {Code::dependency_failed, previous.cause, previous.origin};
    origin_context = context;
    std::snprintf(message.data(), message.size(), "%sdependency failed in context %llu at job %llu",
                  peer ? "peer " : "", static_cast<unsigned long long>(context),
                  static_cast<unsigned long long>(previous.origin));
  }

  void failure(Code code, std::uint64_t origin, const char* description) noexcept {
    completion = {code, code, origin};
    std::snprintf(message.data(), message.size(), "%s", description);
  }
};

class Signal final {
public:
  Signal(const std::shared_ptr<Scheduler>& owner, std::uint64_t id, std::uint64_t stream,
         Priority priority, const Definition& definition)
      : owner(owner) {
    profile.job = id;
    profile.stream = stream;
    profile.priority = priority;
    profile.queued_ns = timestamp();
    profile.kind = definition.kind;
    profile.label = definition.label;
    profile.bytes_read = definition.read_bytes;
    profile.bytes_written = definition.write_bytes;
  }

  Completion query() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return profile.completion;
  }

  Completion wait_until(Clock::time_point end) const {
    std::unique_lock<std::mutex> lock(mutex_);
    if (profile.completion.status != Code::pending) {
      return profile.completion;
    }
    if (worker_thread) {
      return {Code::would_deadlock, Code::would_deadlock, profile.job};
    }
    const auto done = [this] {
      return profile.completion.status != Code::pending;
    };
    if (end == Clock::time_point::max()) {
      ready_.wait(lock, done);
    } else if (!ready_.wait_until(lock, end, done)) {
      return {Code::timeout, Code::timeout, profile.job};
    }
    return profile.completion;
  }

  Profile snapshot() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return profile;
  }

  std::string message() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return message_.data();
  }

  void start(std::uint32_t worker) {
    std::lock_guard<std::mutex> lock(mutex_);
    profile.worker = worker;
    profile.start_ns = timestamp();
  }

  void finish(const Result& result) {
    {
      std::lock_guard<std::mutex> lock(mutex_);
      profile.finish_ns = timestamp();
      origin_context = result.origin_context ? result.origin_context : profile.context;
      profile.completion = result.completion;
      message_ = result.message;
    }
    ready_.notify_all();
  }

  // The scheduler also holds its queue lock for every mutation of the profile.
  const std::weak_ptr<Scheduler> owner;
  Profile profile;
  // Written once at completion. A peer reads this after query() observes
  // the terminal status, even when a failure has crossed several contexts.
  std::uint64_t origin_context = 0;

private:
  mutable std::mutex mutex_;
  mutable std::condition_variable ready_;
  std::array<char, 256> message_{};
};

class StreamState final {
public:
  StreamState(std::shared_ptr<Scheduler> scheduler, std::uint64_t id, Priority priority)
      : scheduler(std::move(scheduler))
      , id(id)
      , priority(priority) {}

  const std::shared_ptr<Scheduler> scheduler;
  const std::uint64_t id;
  const Priority priority;
  std::shared_ptr<Signal> tail;
};

class EventState final {
public:
  mutable std::mutex mutex;
  Stamp stamp{};
};

struct Dependency {
  std::shared_ptr<Signal> signal;
  bool propagate;
};

struct Work {
  Work(const std::shared_ptr<const Definition>& definition, std::shared_ptr<Signal> signal,
       std::uint64_t dispatch_count)
      : definition(definition)
      , uses(definition->uses)
      , domain(definition->domain)
      , signal(std::move(signal))
      , queued_after(dispatch_count) {}

  void depend(const std::shared_ptr<Signal>& previous, std::size_t& budget) {
    require(budget != 0, Code::queue_full, "dependency budget");
    --budget;
    dependencies.push_back({previous, true});
    ++signal->profile.dependency_count;
  }

  void order_after(const Work& previous, std::size_t& budget) {
    if (!previous.domain.conflicts(domain) && !conflicts(previous.uses, uses)) {
      return;
    }
    require(budget != 0, Code::queue_full, "hazard budget");
    --budget;
    dependencies.push_back({previous.signal, false});
    ++signal->profile.hazards;
  }

  bool ready() const noexcept {
    if (claimed) {
      return false;
    }
    for (const auto& dependency : dependencies) {
      if (dependency.signal->profile.completion.status == Code::pending) {
        return false;
      }
    }
    // A remote signal has a different scheduler lock. Its mutex also
    // publishes the staged producer bytes to the consuming worker.
    return !external || detached || external->query().status != Code::pending;
  }

  std::size_t dependency_count() const noexcept {
    return dependencies.size() + (external ? 1 : 0);
  }

  Result initial_result() const noexcept {
    Result result;
    for (const auto& dependency : dependencies) {
      const auto completion = dependency.signal->profile.completion;
      if (dependency.propagate && !completion.ok()) {
        result.dependency(completion, dependency.signal->origin_context, false);
        return result;
      }
    }
    if (external && !detached) {
      const auto completion = external->query();
      if (!completion.ok()) {
        result.dependency(completion, external->origin_context, true);
        return result;
      }
    }
    if (cancel_requested) {
      result.failure(Code::cancelled, signal->profile.job, "cancelled before dispatch");
    }
    return result;
  }

  void run(Result& result) noexcept {
    if (definition->kind == Kind::retire) {
      Access::owner(uses.front().buffer)->release();
    } else if (result.completion.ok()) {
      try {
        definition->execute();
      } catch (const Error& error) {
        auto code = error.code();
        // Unknown and reserved statuses cannot describe terminal callback failures.
        if (code == Code::success || code == Code::pending || code == Code::timeout
            || code == Code::would_deadlock || code == Code::dependency_failed
            || code == Code::cancelled || std::string_view(name(code)) == "unknown") {
          code = Code::callback_failed;
        }
        result.failure(code, signal->profile.job, error.what());
      } catch (const std::bad_alloc& error) {
        result.failure(Code::out_of_memory, signal->profile.job, error.what());
      } catch (const std::exception& error) {
        result.failure(Code::callback_failed, signal->profile.job, error.what());
      } catch (...) {
        result.failure(Code::callback_failed, signal->profile.job, "nonstandard host exception");
      }
    }
    // A captured object's destructor can itself call into the runtime.
    definition.reset();
  }

  std::shared_ptr<const Definition> definition;
  std::vector<Use> uses;
  const DomainUse domain;
  const std::shared_ptr<Signal> signal;
  const std::uint64_t queued_after;
  std::vector<Dependency> dependencies;
  std::shared_ptr<Signal> external;
  std::weak_ptr<Scheduler> consumer;
  bool detached = false;
  bool claimed = false;
  bool cancel_requested = false;
};

class Scheduler final : public std::enable_shared_from_this<Scheduler> {
public:
  explicit Scheduler(const Options& options)
      : id(next_context_id())
      , pool(std::make_shared<Pool>(options))
      , capacity_(options.queue_capacity)
      , dependency_budget_(options.dependency_budget)
      , staging_limit_(options.staging_limit)
      , trace_(options.trace_capacity)
      , remaining_workers_(options.workers) {}

  void check_open() const {
    std::lock_guard<std::mutex> lock(mutex_);
    require(open_, Code::closed, "context closed");
  }

  void partition() {
    std::lock_guard<std::mutex> lock(mutex_);
    require(open_ && !partitioned_, Code::wrong_context, "context already assigned or closed");
    partitioned_ = true;
  }

  void stop(bool cancel = false) {
    {
      std::lock_guard<std::mutex> lock(mutex_);
      open_ = false;
      if (cancel) {
        for (auto& work : queue_) {
          if (!work.claimed && work.signal->profile.kind != Kind::retire) {
            // A quarantined consumer must not wait indefinitely for
            // a foreign context. The producer still owns its packet.
            work.detached = true;
            work.cancel_requested = true;
          }
        }
      }
    }
    changed_.notify_all();
  }

  Stream stream(Priority priority) {
    require(priority == Priority::high || priority == Priority::normal || priority == Priority::low,
            Code::invalid_argument, "invalid stream priority");
    std::lock_guard<std::mutex> lock(mutex_);
    require(open_, Code::closed, "context closed");
    require(last_stream_ != std::numeric_limits<std::uint64_t>::max(),
            Code::out_of_range, "stream identity space exhausted");
    auto state = std::make_shared<StreamState>(shared_from_this(), last_stream_ + 1, priority);
    ++last_stream_;
    return Access::stream(std::move(state));
  }

  std::vector<Ticket> submit(StreamState& stream, const std::vector<Step>& steps,
                             const std::vector<Ticket>& after) {
    Admission plan;
    {
      std::lock_guard<std::mutex> lock(mutex_);
      prepare(plan, stream, steps, after);
      commit(plan, stream);
    }
    changed_.notify_all();
    return std::move(plan.tickets);
  }

  static std::pair<Ticket, Ticket> relay(const Endpoint& source, const Endpoint& destination) {
    const auto& from = Access::state(source.stream);
    const auto& to = Access::state(destination.stream);
    const auto& producer = from->scheduler;
    const auto& consumer = to->scheduler;
    require(producer != consumer, Code::wrong_context, "peer transfer needs distinct contexts");
    Admission read;
    Admission write;
    {
      std::scoped_lock lock(producer->mutex_, consumer->mutex_);
      producer->prepare(read, *from, {{source.command, {}}}, source.after);
      consumer->prepare(write, *to, {{destination.command, {}}}, destination.after);
      require(write.remaining != 0, Code::queue_full, "peer dependency budget");
      --write.remaining;
      auto& first = read.work.front();
      auto& second = write.work.front();
      first.consumer = consumer;
      second.external = first.signal;
      ++second.signal->profile.dependency_count;
      producer->commit(read, *from);
      consumer->commit(write, *to);
    }
    producer->changed_.notify_all();
    consumer->changed_.notify_all();
    return {std::move(read.tickets.front()), std::move(write.tickets.front())};
  }

  bool cancel(const Signal& signal) {
    std::lock_guard<std::mutex> lock(mutex_);
    if (signal.profile.kind == Kind::retire) {
      return false;
    }
    for (auto& work : queue_) {
      if (work.signal.get() == &signal && !work.claimed && !work.cancel_requested) {
        work.cancel_requested = true;
        return true;
      }
    }
    return false;
  }

  std::shared_ptr<Signal> tail(const StreamState& stream) const {
    std::lock_guard<std::mutex> lock(mutex_);
    return stream.tail;
  }

  void reset(StreamState& stream) {
    std::lock_guard<std::mutex> lock(mutex_);
    require(open_, Code::closed, "context closed");
    require(!stream.tail || stream.tail->profile.completion.status != Code::pending,
            Code::busy, "stream still has outstanding work");
    stream.tail.reset();
  }

  Completion synchronize(Clock::time_point end) const {
    std::vector<std::shared_ptr<Signal>> pending;
    {
      std::lock_guard<std::mutex> lock(mutex_);
      pending.reserve(queue_.size());
      for (const auto& work : queue_) {
        pending.push_back(work.signal);
      }
    }
    auto status = success;
    for (const auto& signal : pending) {
      const auto result = signal->wait_until(end);
      if (result.status == Code::timeout || result.status == Code::would_deadlock) {
        return result;
      }
      if (status.ok() && !result.ok()) {
        status = result;
      }
    }
    return status;
  }

  QueueStats stats() const {
    std::lock_guard<std::mutex> lock(mutex_);
    return stats_;
  }

  std::vector<Profile> take_traces() {
    std::lock_guard<std::mutex> lock(mutex_);
    std::vector<Profile> result;
    result.reserve(trace_count_);
    for (std::size_t i = 0; i < trace_count_; ++i) {
      result.push_back(trace_[(trace_head_ + i) % trace_.size()]->profile);
    }
    for (std::size_t i = 0; i < trace_count_; ++i) {
      trace_[(trace_head_ + i) % trace_.size()].reset();
    }
    trace_head_ = 0;
    trace_count_ = 0;
    return result;
  }

  void loop(std::uint32_t worker) {
    worker_thread = true;
    for (;;) {
      std::unique_lock<std::mutex> lock(mutex_);
      auto work = select();
      while (work == queue_.end()) {
        if (!open_ && queue_.empty()) {
          if (!--remaining_workers_ && partitioned_) {
            pool->seal();
          }
          return;
        }
        changed_.wait(lock);
        work = select();
      }
      const auto signal = work->signal;
      Result result = work->initial_result();
      work->claimed = true;
      if (result.completion.ok() || signal->profile.kind == Kind::retire) {
        signal->start(worker);
      }
      ++dispatch_count_;
      ++stats_.running;
      auto* active = &*work;
      lock.unlock();
      active->run(result);
      lock.lock();
      auto peer = work->consumer.lock();
      stats_.dependencies -= work->dependency_count();
      queue_.erase(work);
      update_statistics(result.completion);
      append_trace(signal);
      signal->finish(result);
      lock.unlock();
      changed_.notify_all();
      if (peer) {
        peer->wake_consumer();
      }
    }
  }

  const std::uint64_t id;
  const std::shared_ptr<Pool> pool;

private:
  struct Admission {
    std::list<Work> work;
    std::vector<Ticket> tickets;
    std::size_t remaining = 0;
  };

  void prepare(Admission& plan, StreamState& stream, const std::vector<Step>& steps,
               const std::vector<Ticket>& after) {
    auto& staged = plan.work;
    auto& tickets = plan.tickets;
    auto& budget = plan.remaining;
    require(!steps.empty(), Code::invalid_argument, "empty command batch");
    require(after.size() <= capacity_, Code::out_of_range, "too many external dependencies");
    require(open_, Code::closed, "context closed");
    require(steps.size() <= capacity_ - queue_.size(), Code::queue_full, "queue capacity");
    require(steps.size() <= std::numeric_limits<std::uint64_t>::max() - stats_.submitted,
            Code::out_of_range, "job identity space exhausted");
    for (const auto& ticket : after) {
      require(Access::signal(ticket)->owner.lock().get() == this, Code::wrong_context,
              "foreign dependency");
    }
    tickets.reserve(steps.size());
    budget = dependency_budget_ - stats_.dependencies;
    for (const auto& step : steps) {
      const auto& definition = Access::definition(step.command);
      validate(*definition);
      require(definition->kind != Kind::retire || steps.size() == 1,
              Code::invalid_argument, "retirement cannot be replayed");
      const auto job = stats_.submitted + tickets.size() + 1;
      auto signal = std::make_shared<Signal>(shared_from_this(), job, stream.id,
                                             stream.priority, *definition);
      signal->profile.context = id;
      Work next(definition, signal, dispatch_count_);
      if (step.predecessors.empty()) {
        if (stream.tail) {
          next.depend(stream.tail, budget);
        }
        for (const auto& ticket : after) {
          next.depend(Access::signal(ticket), budget);
        }
      } else {
        for (auto index : step.predecessors) {
          require(index < tickets.size(), Code::invalid_argument, "batch is not topological");
          next.depend(Access::signal(tickets[index]), budget);
        }
      }
      // Internal batch hazards are already ordered by the verified graph.
      for (const auto& previous : queue_) {
        next.order_after(previous, budget);
      }
      tickets.emplace_back(Access::ticket(std::move(signal)));
      staged.emplace_back(std::move(next));
    }
  }

  void commit(Admission& plan, StreamState& stream) noexcept {
    auto& staged = plan.work;
    const auto budget = plan.remaining;
    // Nothing after the retirement transition may fail before admission.
    if (staged.front().definition->kind == Kind::retire) {
      Access::owner(staged.front().uses.front().buffer)->mark_retiring();
    }
    stream.tail = staged.back().signal;
    stats_.submitted += staged.size();
    queue_.splice(queue_.end(), staged);
    stats_.dependencies = dependency_budget_ - budget;
    stats_.peak_dependencies = std::max(stats_.peak_dependencies, stats_.dependencies);
    stats_.outstanding = queue_.size();
    stats_.peak_outstanding = std::max(stats_.peak_outstanding, queue_.size());
  }

  void wake_consumer() {
    // Pair the notification with the waiter's predicate check. The
    // producer releases its own scheduler lock before entering here.
    std::lock_guard<std::mutex> lock(mutex_);
    changed_.notify_all();
  }

  void validate(const Definition& definition) const {
    require(definition.staging_bytes <= staging_limit_,
            Code::out_of_memory, "command exceeds per-worker staging limit");
    require(!definition.domain.owner || definition.domain.owner->pool == pool,
            Code::wrong_context, "foreign command domain");
    for (const auto& use : definition.uses) {
      require(Access::owner(use.buffer)->pool == pool, Code::wrong_context, "foreign buffer");
      require(use.buffer.active(), Code::retired, "retired buffer");
    }
  }

  std::list<Work>::iterator select() noexcept {
    auto selected = queue_.end();
    unsigned highest = 0;
    for (auto it = queue_.begin(); it != queue_.end(); ++it) {
      if (!it->ready()) {
        continue;
      }
      const auto age = dispatch_count_ - it->queued_after;
      const auto priority = static_cast<unsigned>(it->signal->profile.priority);
      const auto promoted = std::min<std::uint64_t>(2, priority + age / 32);
      if (selected == queue_.end() || promoted > highest) {
        selected = it;
        highest = static_cast<unsigned>(promoted);
        if (highest == 2) {
          break;
        }
      }
    }
    return selected;
  }

  void update_statistics(Completion completion) noexcept {
    --stats_.running;
    stats_.outstanding = queue_.size();
    switch (completion.status) {
    case Code::success:
      ++stats_.succeeded;
      break;
    case Code::dependency_failed:
      ++stats_.skipped;
      break;
    case Code::cancelled:
      ++stats_.cancelled;
      break;
    default:
      ++stats_.failed;
      break;
    }
  }

  void append_trace(const std::shared_ptr<Signal>& signal) noexcept {
    if (trace_.empty()) {
      return;
    }
    if (trace_count_ == trace_.size()) {
      trace_[trace_head_] = signal;
      trace_head_ = (trace_head_ + 1) % trace_.size();
      ++stats_.dropped_traces;
    } else {
      trace_[(trace_head_ + trace_count_) % trace_.size()] = signal;
      ++trace_count_;
    }
  }

  const std::size_t capacity_;
  const std::size_t dependency_budget_;
  const std::size_t staging_limit_;
  mutable std::mutex mutex_;
  std::condition_variable changed_;
  std::list<Work> queue_;
  std::uint64_t last_stream_ = 0;
  std::uint64_t dispatch_count_ = 0;
  QueueStats stats_;
  bool open_ = true;
  std::vector<std::shared_ptr<Signal>> trace_;
  std::size_t trace_head_ = 0;
  std::size_t trace_count_ = 0;
  std::size_t remaining_workers_;
  bool partitioned_ = false;
};

void validate_options(const Options& options) {
  require(options.workers > 0 && options.workers <= 64,
          Code::invalid_argument, "worker count must be in [1, 64]");
  require(options.queue_capacity > 0 && options.queue_capacity <= 65536,
          Code::invalid_argument, "queue capacity must be in [1, 65536]");
  require(options.dependency_budget > 0 && options.dependency_budget <= 4194304,
          Code::invalid_argument, "dependency budget must be in [1, 4194304]");
  require(options.staging_limit > 0, Code::invalid_argument, "zero staging limit");
  require(options.trace_capacity <= 1048576, Code::invalid_argument, "trace capacity too large");
  require(options.slab_size > 0 && options.slab_size % Slab::alignment == 0,
          Code::invalid_argument, "slab size must be a positive multiple of 256");
  require(options.slab_size <= options.memory_limit, Code::invalid_argument,
          "slab exceeds pool capacity");
}

void require_controller() {
  require(!worker_thread, Code::would_deadlock, "worker cannot join a context");
}

class ContextState final {
public:
  explicit ContextState(const Options& options) {
    validate_options(options);
    scheduler = std::make_shared<Scheduler>(options);
    workers_.reserve(options.workers);
    try {
      for (std::size_t i = 0; i < options.workers; ++i) {
        workers_.emplace_back([owner = scheduler, worker = static_cast<std::uint32_t>(i + 1)] {
          owner->loop(worker);
        });
      }
    } catch (...) {
      stop(false);
      throw;
    }
  }

  ~ContextState() {
    // Last ownership can be a callable held by one of the workers itself.
    stop(worker_thread);
  }

  void stop(bool detach) {
    std::lock_guard<std::mutex> lock(close_mutex_);
    scheduler->stop();
    for (auto& thread : workers_) {
      if (detach) {
        thread.detach();
      } else {
        thread.join();
      }
    }
    workers_.clear();
  }

  std::shared_ptr<Scheduler> scheduler;

private:
  std::mutex close_mutex_;
  std::vector<std::thread> workers_;
};

std::shared_ptr<Pool> Access::partition(Context& context, std::weak_ptr<Scheduler>& controller) {
  const auto& scheduler = context.state_->scheduler;
  scheduler->partition();
  controller = scheduler;
  return scheduler->pool;
}

void Access::halt(const std::weak_ptr<Scheduler>& controller, bool cancel) {
  if (const auto scheduler = controller.lock()) {
    scheduler->stop(cancel);
  }
}

std::pair<Ticket, Ticket> relay(const Endpoint& source, const Endpoint& destination) {
  return Scheduler::relay(source, destination);
}

std::shared_ptr<Pool> capture_pool(const Stream& stream) {
  const auto& state = Access::state(stream);
  state->scheduler->check_open();
  return state->scheduler->pool;
}

std::vector<Ticket> submit_batch(const Stream& stream, const std::vector<Step>& steps,
                                 const std::vector<Ticket>& after) {
  const auto& state = Access::state(stream);
  return state->scheduler->submit(*state, steps, after);
}

} // namespace aigpu::b2::detail

namespace aigpu::b2 {

Ticket::Ticket(std::shared_ptr<detail::Signal> signal)
    : signal_(std::move(signal)) {}

bool Ticket::valid() const noexcept {
  return signal_ != nullptr;
}

std::uint64_t Ticket::id() const noexcept {
  return signal_ ? signal_->profile.job : 0;
}

Completion Ticket::query() const {
  return detail::Access::signal(*this)->query();
}

Completion Ticket::wait() const {
  return detail::Access::signal(*this)->wait_until(detail::Clock::time_point::max());
}

Completion Ticket::wait_for(std::chrono::nanoseconds timeout) const {
  return detail::Access::signal(*this)->wait_until(detail::deadline(timeout));
}

bool Ticket::cancel() const {
  const auto& signal = detail::Access::signal(*this);
  auto owner = signal->owner.lock();
  return owner && owner->cancel(*signal);
}

Profile Ticket::profile() const {
  return detail::Access::signal(*this)->snapshot();
}

std::string Ticket::message() const {
  return detail::Access::signal(*this)->message();
}

Stream::Stream(std::shared_ptr<detail::StreamState> state)
    : state_(std::move(state)) {}

std::uint64_t Stream::id() const noexcept {
  return state_ ? state_->id : 0;
}

Priority Stream::priority() const {
  return detail::Access::state(*this)->priority;
}

Ticket Stream::submit(Command command, const std::vector<Ticket>& after) const {
  return detail::submit_batch(*this, {{std::move(command), {}}}, after).front();
}

Ticket Stream::marker(std::string label) const {
  return submit(Command::marker(std::move(label)));
}

Ticket Stream::wait(const Ticket& event) const {
  return submit(Command::marker("wait"), {event});
}

Ticket Stream::upload(Buffer destination, const void* source, std::size_t size) const {
  return submit(Command::upload(std::move(destination), source, size));
}

Ticket Stream::copy(Buffer destination, Buffer source) const {
  return submit(Command::copy(std::move(destination), std::move(source)));
}

Ticket Stream::fill(Buffer destination, std::uint8_t byte) const {
  return submit(Command::fill(std::move(destination), byte));
}

Readback Stream::download(Buffer source) const {
  auto storage = std::make_shared<std::vector<std::uint8_t>>();
  auto command = detail::Access::command(Kind::download, "download", {{std::move(source), Mode::read}},
                                         [storage](Arguments& args) {
    const auto* bytes = args.read(0);
    storage->assign(bytes, bytes + args.size(0));
  });
  return Readback(submit(std::move(command)), std::move(storage));
}

Ticket Stream::retire(Buffer allocation) const {
  const auto& owner = detail::Access::owner(allocation);
  detail::require(owner != nullptr, Code::invalid_handle, "empty retirement handle");
  detail::require(allocation.size() == owner->size, Code::invalid_argument,
                  "retirement requires the whole allocation");
  auto command = detail::Access::command(Kind::retire, "retire", {{allocation, Mode::write}}, {});
  return submit(std::move(command));
}

Completion Stream::query() const {
  const auto& state = detail::Access::state(*this);
  const auto tail = state->scheduler->tail(*state);
  return tail ? tail->query() : detail::success;
}

Completion Stream::synchronize() const {
  return synchronize_for(detail::Duration::max());
}

Completion Stream::synchronize_for(std::chrono::nanoseconds timeout) const {
  const auto end = detail::deadline(timeout);
  const auto& state = detail::Access::state(*this);
  const auto tail = state->scheduler->tail(*state);
  return tail ? tail->wait_until(end) : detail::success;
}

void Stream::reset() const {
  const auto& state = detail::Access::state(*this);
  state->scheduler->reset(*state);
}

Event::Event()
    : state_(std::make_shared<detail::EventState>()) {}

Stamp Event::record(const Stream& stream) const {
  detail::require(state_ != nullptr, Code::invalid_handle, "empty event");
  const auto& source = detail::Access::state(stream);
  std::lock_guard<std::mutex> lock(state_->mutex);
  auto& stamp = state_->stamp;
  detail::require(stamp.generation < std::numeric_limits<std::uint64_t>::max(),
                  Code::out_of_range, "event generation space exhausted");
  if (stamp.ticket.valid()) {
    const auto& previous = detail::Access::signal(stamp.ticket);
    detail::require(previous->owner.lock() == source->scheduler, Code::wrong_context,
                    "event already bound to another context");
  }
  stamp.ticket = stream.marker("record");
  ++stamp.generation;
  return stamp;
}

Stamp Event::snapshot() const {
  detail::require(state_ != nullptr, Code::invalid_handle, "empty event");
  std::lock_guard<std::mutex> lock(state_->mutex);
  detail::require(state_->stamp.generation > 0, Code::invalid_handle, "event not yet recorded");
  return state_->stamp;
}

Ticket Event::wait(const Stream& stream) const {
  return stream.wait(snapshot().ticket);
}

Context::Context(const Options& options)
    : state_(std::make_unique<detail::ContextState>(options)) {}

Context::~Context() = default;

std::uint64_t Context::id() const noexcept {
  return state_->scheduler->id;
}

Stream Context::stream(Priority priority) const {
  return state_->scheduler->stream(priority);
}

Buffer Context::allocate(std::size_t bytes) const {
  state_->scheduler->check_open();
  return detail::Access::buffer(state_->scheduler->pool->allocate(bytes));
}

bool Context::owns(const Buffer& buffer) const noexcept {
  const auto& allocation = detail::Access::owner(buffer);
  return allocation && allocation->pool == state_->scheduler->pool;
}

bool Context::owns(const Stream& stream) const noexcept {
  return stream.id() != 0 && detail::Access::state(stream)->scheduler == state_->scheduler;
}

PoolStats Context::pool_stats() const {
  return state_->scheduler->pool->stats();
}

QueueStats Context::queue_stats() const {
  return state_->scheduler->stats();
}

std::vector<Profile> Context::take_traces() const {
  return state_->scheduler->take_traces();
}

std::size_t Context::trim(std::size_t keep_bytes) const {
  return state_->scheduler->pool->trim(keep_bytes);
}

Completion Context::synchronize() const {
  return synchronize_for(detail::Duration::max());
}

Completion Context::synchronize_for(std::chrono::nanoseconds timeout) const {
  return state_->scheduler->synchronize(detail::deadline(timeout));
}

void Context::close() {
  detail::require_controller();
  state_->stop(false);
}

} // namespace aigpu::b2
