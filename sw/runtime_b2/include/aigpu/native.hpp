// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/runtime.hpp>
#include <vortex2.h>

#include <array>
#include <type_traits>

namespace aigpu::b2::native {

namespace impl {
struct DeviceState;
struct QueueState;
struct BufferState;
struct ModuleState;
struct ImageData;
struct EventState;
struct LaunchData;
struct BridgeState;
struct Lease;
struct Access;
}

class Buffer;
class Module;
class Kernel;
class Queue;
class Timeline;
class Bridge;
class Pipeline;
class PagePool;

/// Values queried from the open device. Rates are the platform's nominal limits.
struct Capabilities {
  std::uint64_t version;
  std::uint64_t isa;
  std::uint32_t xlen;
  std::uint32_t threads;
  std::uint32_t warps;
  std::uint32_t cores;
  std::uint32_t clusters;
  std::uint32_t cores_per_socket;
  std::uint32_t issue_width;
  std::uint32_t line_bytes;
  std::uint32_t banks;
  std::uint64_t bank_bytes;
  std::uint64_t global_bytes;
  std::uint64_t local_bytes;
  std::uint64_t clock_mhz;
  std::uint64_t peak_mb_per_second;
  bool vm;
  std::uint64_t pinned_bytes;

  bool supports(std::uint64_t required_isa) const noexcept;
};

struct MemoryInfo {
  std::uint64_t free;
  std::uint64_t used;
  std::uint64_t pinned_free;
};

struct Entry {
  std::string name;
  std::uint64_t pc;
};

struct ImageLimits {
  std::size_t file_bytes = 256 * 1024 * 1024;
  std::uint64_t memory_bytes = 1024 * 1024 * 1024;
  std::size_t entries = 65536;
};

/// Immutable, checked Vortex kernel image. Load only trusted device programs.
class Image final {
public:
  static Image read(const std::string& path, const ImageLimits& limits = {});
  static Image parse(const void* bytes, std::size_t size, const ImageLimits& limits = {});

  std::uint64_t base() const;
  std::uint64_t size() const;
  std::size_t payload_size() const;
  const std::vector<Entry>& entries() const &;
  std::vector<Entry> entries() &&;

private:
  friend struct impl::Access;
  explicit Image(std::shared_ptr<const impl::ImageData> data);

  std::shared_ptr<const impl::ImageData> data_;
};

struct QueueOptions {
  Priority priority = Priority::normal;
  bool profiling = true;

  /// Submission fails with queue_full when either in-flight limit is exhausted.
  std::size_t capacity = 1024;
  std::size_t staging_bytes = 128 * 1024 * 1024;
};

enum class Placement : std::uint8_t { regular, physical };

/// One live dispatcher device per process. Copies share the open session.
/// Set VORTEX_DRIVER before opening and leave the process environment unchanged.
class Device final {
public:
  Device() = default;
  static std::uint32_t count();
  static Device open(const std::string& driver, std::uint32_t ordinal = 0);

  vx_device_h handle() const;
  std::string driver() const;
  std::uint32_t ordinal() const;
  Capabilities capabilities() const;
  MemoryInfo memory_info() const;

  /// Reclaim completed payloads on all queues without waiting for new work.
  std::size_t collect() const;

  Buffer allocate(std::size_t bytes, Placement placement = Placement::regular) const;
  Module load(const Image& image) const;
  Queue queue(const QueueOptions& options = {}) const;
  Timeline timeline() const;

private:
  friend struct impl::Access;
  explicit Device(std::shared_ptr<impl::DeviceState> state);

  std::shared_ptr<impl::DeviceState> state_;
};

/// handle() returns the allocation handle. address() includes the slice offset.
class Buffer final {
public:
  Buffer() = default;
  vx_buffer_h handle() const;
  Device device() const;
  std::uint64_t address() const;
  Placement placement() const;
  std::size_t size() const noexcept;
  std::size_t offset() const noexcept;
  bool contains(const Buffer& other) const noexcept;
  bool overlaps(const Buffer& other) const noexcept;
  Buffer slice(std::size_t offset, std::size_t bytes) const;

private:
  friend struct impl::Access;
  Buffer(std::shared_ptr<impl::BufferState> state, std::size_t offset, std::size_t size);

  std::shared_ptr<impl::BufferState> state_;
  std::shared_ptr<impl::Lease> lease_;
  std::size_t offset_ = 0;
  std::size_t size_ = 0;
};

struct Extent {
  std::size_t width;
  std::size_t rows = 1;
  std::size_t slices = 1;
};

struct Pitches {
  std::size_t row = 0;
  std::size_t slice = 0;
};

/// A device-side rectangle, possibly pitched. Host transfers are always packed.
/// Use a buffer slice to specify the byte origin. Width and pitches are in bytes.
class Region final {
public:
  Region(Buffer buffer);
  Region(Buffer buffer, Extent extent, Pitches pitches = {});

  const Buffer& envelope() const noexcept;
  Extent extent() const noexcept;
  Pitches pitches() const noexcept;
  std::size_t bytes() const noexcept;
  bool contiguous() const noexcept;

private:
  Buffer envelope_;
  Extent extent_;
  Pitches pitches_;
  std::size_t bytes_ = 0;
};

class Module final {
public:
  Module() = default;
  vx_module_h handle() const;
  Device device() const;
  std::vector<Entry> entries() const;
  Kernel kernel(const std::string& name) const;

private:
  friend struct impl::Access;
  explicit Module(std::shared_ptr<impl::ModuleState> state);

  std::shared_ptr<impl::ModuleState> state_;
};

class Kernel final {
public:
  Kernel() = default;
  vx_kernel_h handle() const;
  Module module() const;
  Entry entry() const;
  std::array<std::uint32_t, 3> block_hint() const;

private:
  friend struct impl::Access;
  Kernel(std::shared_ptr<impl::ModuleState> state, std::size_t index);

  std::shared_ptr<impl::ModuleState> state_;
  std::size_t index_ = 0;
};

struct Dimensions {
  std::uint32_t x = 1;
  std::uint32_t y = 1;
  std::uint32_t z = 1;
};

struct Geometry {
  Dimensions grid;
  Dimensions block;
  Dimensions cluster;
  std::uint32_t local_bytes = 0;

  /// Round the grid up to cover the extent. Kernels must guard partial blocks.
  static Geometry cover(Dimensions items, Dimensions block, std::uint32_t local_bytes = 0);
};

/// Resource bounds implied by the launch shape and the reported device caps.
struct Occupancy {
  std::uint32_t dimensions;
  std::uint32_t threads_per_block;
  std::uint32_t warps_per_block;
  std::uint32_t blocks_per_cluster;
  std::uint32_t clusters_per_core;
  std::uint32_t idle_lanes_per_block;
  std::uint64_t grid_blocks;
  std::uint64_t grid_threads;
  std::uint64_t minimum_waves;
};

Occupancy occupancy(const Capabilities& caps, const Geometry& geometry);

struct Binding {
  Buffer buffer;
  Mode mode;
};

/// A copied argument block with explicit device-buffer lifetimes. Offsets refer
/// to the kernel's ABI. bind() writes a 64-bit address in little endian.
class Params final {
public:
  explicit Params(std::size_t bytes);
  Params(const void* initial, std::size_t bytes);

  template <typename T>
  static Params copy(const T& value) {
    static_assert(std::is_trivially_copyable_v<T>, "kernel arguments must be trivially copyable");
    return Params(&value, sizeof(T));
  }

  template <typename T>
  Params& set(std::size_t offset, const T& value) {
    static_assert(std::is_trivially_copyable_v<T>, "kernel arguments must be trivially copyable");
    return write(offset, &value, sizeof(T));
  }

  Params& write(std::size_t offset, const void* source, std::size_t bytes);
  Params& bind(std::size_t offset, Buffer buffer, Mode mode);

  /// Retain memory reached indirectly, for instance through a descriptor table.
  Params& retain(Buffer buffer, Mode mode);

  const std::vector<std::uint8_t>& bytes() const noexcept;
  const std::vector<Binding>& bindings() const noexcept;

private:
  friend struct impl::Access;
  void check_write(std::size_t offset, std::size_t bytes) const;

  std::vector<std::uint8_t> bytes_;
  std::vector<Binding> bindings_;
  std::vector<std::size_t> addresses_;
};

/// An immutable, validated dispatch. The kernel, image and all declared device
/// bindings stay alive until the queue has observed retirement.
class Launch final {
public:
  Launch(Kernel kernel, Geometry geometry, Params params);
  Kernel kernel() const;
  Geometry geometry() const;
  Occupancy occupancy() const;
  const Params& params() const &;
  Params params() &&;

private:
  friend struct impl::Access;
  std::shared_ptr<const impl::LaunchData> data_;
};

/// One CP ring batch. The limit leaves space for every descriptor even when
/// the backend encodes each register write as its own ring command.
class Batch final {
public:
  static constexpr std::size_t max_launches = 32;

  explicit Batch(std::vector<Launch> launches);
  const std::vector<Launch>& launches() const noexcept;
  std::size_t argument_bytes() const noexcept;

private:
  std::vector<Launch> launches_;
  std::size_t argument_bytes_ = 0;
};

/// An immutable native completion. Timed waits return false for a pending
/// command. An asynchronous command failure throws Error on every wait.
class Event final {
public:
  Event() = default;
  vx_event_h handle() const;
  std::uint64_t id() const;
  void wait() const;
  bool wait_for(std::chrono::nanoseconds timeout) const;
  bool ready() const;
  vx_profile_info_t profile() const;

private:
  friend struct impl::Access;
  explicit Event(std::shared_ptr<impl::EventState> state);

  std::shared_ptr<impl::EventState> state_;
};

/// A separate host/queue-signaled counter. A timeline can never be used to
/// mark a command complete or to install an unbounded wait on a queue worker.
class Timeline final {
public:
  Timeline() = default;
  vx_event_h handle() const;
  std::uint64_t value() const;
  void signal(std::uint64_t value) const;
  void wait(std::uint64_t value) const;
  bool wait_for(std::uint64_t value, std::chrono::nanoseconds timeout) const;

private:
  friend struct impl::Access;
  explicit Timeline(std::shared_ptr<impl::EventState> state);

  std::shared_ptr<impl::EventState> state_;
};

using WaitList = std::vector<Event>;

/// Wait in list order against a single host deadline.
bool wait_all(const WaitList& events, std::chrono::nanoseconds timeout);

class Download final {
public:
  const Event& event() const noexcept;
  const std::vector<std::uint8_t>& get() const &;
  std::vector<std::uint8_t> get() &&;

private:
  friend struct impl::Access;
  Download(Event event, std::shared_ptr<std::vector<std::uint8_t>> bytes);

  Event event_;
  std::shared_ptr<std::vector<std::uint8_t>> bytes_;
};

struct QueueStats {
  std::uint64_t submitted = 0;
  std::uint64_t retired = 0;
  std::uint64_t failed = 0;
  std::uint64_t launches = 0;
  std::uint64_t batches = 0;
  std::uint64_t host_to_device = 0;
  std::uint64_t device_to_host = 0;
  std::uint64_t device_to_device = 0;
  std::uint64_t filled = 0;
  std::size_t in_flight = 0;
  std::size_t staging_bytes = 0;
  std::size_t peak_in_flight = 0;
  std::size_t peak_staging_bytes = 0;
};

/// In-order native work. Cross-queue DMA hazards require explicit dependencies.
/// Launches are chained across queues to serialize shared KMU programming.
class Queue final {
public:
  Queue() = default;
  vx_queue_h handle() const;
  Device device() const;
  QueueOptions options() const;
  QueueStats stats() const;
  void flush() const;
  void finish() const;

  /// Snapshot source bytes before returning, even if the queue is stalled.
  Event write(const Region& destination, const void* source, std::size_t bytes,
              const WaitList& after = {}) const;
  Download read(const Region& source, const WaitList& after = {}) const;
  Event copy(const Region& destination, const Region& source,
             const WaitList& after = {}) const;
  Event fill(const Buffer& destination, const void* pattern, std::size_t bytes,
             const WaitList& after = {}) const;
  Event fill(const Buffer& destination, std::uint8_t byte,
             const WaitList& after = {}) const;

  Event launch(const Launch& launch, const WaitList& after = {}) const;
  Event batch(const Batch& batch, const WaitList& after = {}) const;
  Event barrier(const WaitList& after = {}) const;
  Event signal(const Timeline& timeline, std::uint64_t value,
               const WaitList& after = {}) const;

  /// Run a synchronous Vortex2 client with exclusive access to this device.
  /// The callback must use only borrowed raw handles and return with all host
  /// pointer lifetimes covered. Its queue is finished on every exit path.
  using Client = std::function<void(vx_device_h, vx_queue_h)>;
  void exclusive(const Client& client) const;

private:
  friend struct impl::Access;
  explicit Queue(std::shared_ptr<impl::QueueState> state);

  std::shared_ptr<impl::QueueState> state_;
};

/// Host stream and graph commands bound to one native queue. Device accesses
/// share one ordering domain, including commands issued via other bridges on
/// the same device. Direct queue operations remain caller-ordered.
class Bridge final {
public:
  Bridge(const Stream& stream, Queue queue);

  Command upload(Region destination, b2::Buffer source) const;
  Command download(b2::Buffer destination, Region source) const;
  Command copy(Region destination, Region source) const;
  Command fill(Buffer destination, const void* pattern, std::size_t bytes) const;
  Command fill(Buffer destination, std::uint8_t byte) const;
  Command launch(Launch dispatch) const;
  Command batch(Batch dispatches) const;

  /// Bind pooled scratch only when the command reaches a worker.
  Command pipeline(Pipeline plan, PagePool pool) const;
  Command barrier() const;

  using Client = std::function<void(vx_device_h, vx_queue_h, b2::Arguments&)>;
  Command exclusive(std::string label, std::vector<Use> host, Client client) const;

  /// Retain external device operands and include their declared byte counts
  /// in graph and execution profiles. The client still owns the access ABI.
  Command exclusive(std::string label, std::vector<Use> host,
                    std::vector<Binding> device_operands, Client client) const;

  /// Run a synchronous group of typed queue operations under the same
  /// host ordering domain as uploads and launches. The queue is drained
  /// on all exits. Direct native accesses still need caller sequencing.
  /// Check individual completion events for asynchronous command errors.
  using Sequence = std::function<void(const Queue&, b2::Arguments&)>;
  Command sequence(std::string label, std::vector<Use> host,
                   std::vector<Binding> device_operands, Sequence function) const;

private:
  friend struct impl::Access;
  std::shared_ptr<impl::BridgeState> state_;
};

} // namespace aigpu::b2::native
