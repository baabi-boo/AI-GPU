// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <cstddef>
#include <cstdint>
#include <chrono>
#include <functional>
#include <memory>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace aigpu::b2 {

namespace detail {
class Allocation;
class ContextState;
class Scheduler;
class Signal;
class StreamState;
class EventState;
class Definition;
class Transfer;
struct Access;
}

enum class Code : std::uint32_t {
  success,
  pending,
  timeout,
  invalid_argument,
  out_of_range,
  invalid_handle,
  wrong_context,
  out_of_memory,
  queue_full,
  busy,
  closed,
  retired,
  cancelled,
  dependency_failed,
  would_deadlock,
  callback_failed,
  not_supported,
  io_error,
  backend_error,
  malformed_data,
  internal_error,
  unmapped,
  access_denied
};

/// Returns a stable name for diagnostic and trace records.
const char* name(Code code) noexcept;

class Error : public std::runtime_error {
public:
  Error(Code code, const std::string& description);
  Code code() const noexcept;

private:
  Code code_;
};

struct Options {
  std::size_t workers = 2;
  std::size_t queue_capacity = 1024;
  std::size_t dependency_budget = 1048576;
  std::size_t memory_limit = 256 * 1024 * 1024;
  std::size_t slab_size = 1024 * 1024;
  std::size_t cache_limit = 16 * 1024 * 1024;
  std::size_t staging_limit = 64 * 1024 * 1024;
  std::size_t trace_capacity = 0;
};

struct PoolStats {
  std::size_t live_buffers = 0;
  std::size_t live_bytes = 0;
  std::size_t reserved_bytes = 0;
  std::size_t idle_bytes = 0;
  std::size_t peak_live_bytes = 0;
  std::size_t peak_reserved_bytes = 0;
  std::uint64_t slab_allocations = 0;
  std::uint64_t slab_evictions = 0;
  std::uint64_t reused_buffers = 0;
};

struct QueueStats {
  std::uint64_t submitted = 0;
  std::uint64_t succeeded = 0;
  std::uint64_t failed = 0;
  std::uint64_t cancelled = 0;
  std::uint64_t skipped = 0;
  std::uint64_t dropped_traces = 0;
  std::size_t running = 0;
  std::size_t outstanding = 0;
  std::size_t peak_outstanding = 0;
  std::size_t dependencies = 0;
  std::size_t peak_dependencies = 0;
};

/// Values describe the first failing predecessor when status is dependency_failed.
struct Completion {
  Code status = Code::pending;
  Code cause = Code::pending;
  std::uint64_t origin = 0;

  bool ok() const noexcept {
    return status == Code::success;
  }
};

enum class Kind : std::uint8_t {
  marker,
  upload,
  download,
  copy,
  fill,
  host,
  retire,
  tensor_copy,
  tensor_fill,
  tensor_gather,
  tensor_scatter,
  tensor_pad,
  tensor_join,
  tensor_split,
  vm_edit,
  vm_release,
  vm_fill,
  vm_copy,
  vm_host,
  managed_access,
  managed_advise,
  managed_prefetch,
  managed_flush,
  native_upload,
  native_download,
  native_copy,
  native_fill,
  native_launch,
  native_batch,
  native_barrier,
  native_client,
  native_pipeline,
  decompress
};

const char* name(Kind kind) noexcept;

enum class Priority : std::uint8_t {
  low,
  normal,
  high
};

/// Host steady-clock timestamps. A command that did not execute has start_ns == 0.
struct Profile {
  std::uint64_t context = 0;
  std::uint32_t worker = 0;
  std::uint64_t job = 0;
  std::uint64_t stream = 0;
  std::uint64_t queued_ns = 0;
  std::uint64_t start_ns = 0;
  std::uint64_t finish_ns = 0;
  std::size_t bytes_read = 0;
  std::size_t bytes_written = 0;
  std::size_t dependency_count = 0;
  std::size_t hazards = 0;
  Priority priority = Priority::normal;
  Kind kind = Kind::marker;
  Completion completion;
  std::string label;
};

/// A checked byte range. Copies retain the storage until the last use or retirement.
class Buffer final {
public:
  Buffer() noexcept = default;

  /// Returns a nonempty subrange, sharing the lifetime of this allocation.
  Buffer slice(std::size_t offset, std::size_t bytes) const;
  std::size_t size() const noexcept;
  std::size_t offset() const noexcept;
  std::uint64_t allocation_id() const noexcept;
  bool active() const noexcept;
  bool overlaps(const Buffer& other) const noexcept;
  bool contains(const Buffer& other) const noexcept;

private:
  friend struct detail::Access;

  Buffer(std::shared_ptr<detail::Allocation> owner, std::size_t offset,
         std::size_t bytes) noexcept;

  std::shared_ptr<detail::Allocation> owner_;
  std::size_t offset_ = 0;
  std::size_t size_ = 0;
};

enum class Mode : std::uint8_t {
  read,
  write,
  read_write
};

struct Use {
  Buffer buffer;
  Mode mode = Mode::read;
};

/// Byte pointers stay valid only for the duration of the host function.
class Arguments final {
public:
  Arguments(const Arguments&) = delete;
  Arguments& operator=(const Arguments&) = delete;

  std::size_t count() const noexcept;
  std::size_t size(std::size_t index) const;
  Mode mode(std::size_t index) const;
  const std::uint8_t* read(std::size_t index) const;
  std::uint8_t* write(std::size_t index);

private:
  friend class detail::Definition;
  friend struct detail::Access;
  explicit Arguments(std::vector<detail::Transfer>& transfers);

  detail::Transfer& checked(std::size_t index) const;
  std::vector<detail::Transfer>& transfers_;
};

using HostFunction = std::function<void(Arguments&)>;

/// Immutable work description. Host functions that are replayed must be reentrant.
class Command final {
public:
  static Command marker(std::string label = "marker");
  static Command upload(Buffer destination, const void* source, std::size_t size);
  static Command copy(Buffer destination, Buffer source);
  static Command fill(Buffer destination, std::uint8_t byte);
  static Command fill(Buffer destination, const void* pattern, std::size_t size);
  static Command host(std::string label, std::vector<Use> uses, HostFunction function);

  Kind kind() const;
  const std::string& label() const;
  /// Ordinary buffer arguments. Virtual addresses are resolved during execution.
  const std::vector<Use>& uses() const;

private:
  friend struct detail::Access;
  explicit Command(std::shared_ptr<const detail::Definition> definition);

  std::shared_ptr<const detail::Definition> definition_;
};

/// Immutable command identity. The completion stays observable after context close.
class Ticket final {
public:
  Ticket() noexcept = default;
  bool valid() const noexcept;
  std::uint64_t id() const noexcept;
  Completion query() const;
  Completion wait() const;
  Completion wait_for(std::chrono::nanoseconds timeout) const;

  /// Requests cancellation if dispatch has not begun. Dependencies still drain.
  bool cancel() const;

  Profile profile() const;
  std::string message() const;

private:
  friend struct detail::Access;
  explicit Ticket(std::shared_ptr<detail::Signal> signal);

  std::shared_ptr<detail::Signal> signal_;
};

/// An asynchronous download that owns its destination.
class Readback final {
public:
  const Ticket& ticket() const noexcept;

  /// Waits and returns the captured bytes, throwing if the transfer failed.
  const std::vector<std::uint8_t>& get() const &;
  std::vector<std::uint8_t> get() &&;

private:
  friend class Stream;
  Readback(Ticket ticket, std::shared_ptr<std::vector<std::uint8_t>> data);

  Ticket ticket_;
  std::shared_ptr<std::vector<std::uint8_t>> data_;
};

/// FIFO command stream. Concurrent submissions linearize at admission.
class Stream final {
public:
  Stream() noexcept = default;
  std::uint64_t id() const noexcept;
  Priority priority() const;
  Ticket submit(Command command, const std::vector<Ticket>& after = {}) const;
  Ticket marker(std::string label = "marker") const;
  Ticket wait(const Ticket& event) const;
  Ticket upload(Buffer destination, const void* source, std::size_t size) const;
  Ticket copy(Buffer destination, Buffer source) const;
  Ticket fill(Buffer destination, std::uint8_t byte) const;
  Readback download(Buffer source) const;

  /// Rejects new uses immediately, then returns the whole allocation to the pool.
  Ticket retire(Buffer allocation) const;
  Completion query() const;
  Completion synchronize() const;
  Completion synchronize_for(std::chrono::nanoseconds timeout) const;

  /// Forgets a previous error on a fully drained stream.
  void reset() const;

private:
  friend struct detail::Access;
  explicit Stream(std::shared_ptr<detail::StreamState> state);

  std::shared_ptr<detail::StreamState> state_;
};

struct Stamp {
  std::uint64_t generation;
  Ticket ticket;
};

/// Each record produces a new snapshot. Previously issued waits never retarget.
class Event final {
public:
  Event();
  Stamp record(const Stream& stream) const;
  Stamp snapshot() const;
  Ticket wait(const Stream& stream) const;

private:
  std::shared_ptr<detail::EventState> state_;
};

/// Host storage and dispatch domain. Accelerators require an explicit backend command.
class Context final {
public:
  explicit Context(const Options& options = {});
  Context(const Context&) = delete;
  Context& operator=(const Context&) = delete;
  ~Context();

  std::uint64_t id() const noexcept;
  Stream stream(Priority priority = Priority::normal) const;
  Buffer allocate(std::size_t bytes) const;
  bool owns(const Buffer& buffer) const noexcept;
  bool owns(const Stream& stream) const noexcept;
  PoolStats pool_stats() const;
  QueueStats queue_stats() const;
  std::vector<Profile> take_traces() const;

  /// Releases idle slabs down to at most keep_bytes and returns the bytes reclaimed.
  std::size_t trim(std::size_t keep_bytes = 0) const;

  /// Waits for a snapshot of outstanding work, excluding later submissions.
  Completion synchronize() const;
  Completion synchronize_for(std::chrono::nanoseconds timeout) const;

  /// Stops admission and drains all accepted work. Individual results remain on tickets.
  void close();

private:
  friend struct detail::Access;
  std::unique_ptr<detail::ContextState> state_;
};

} // namespace aigpu::b2
