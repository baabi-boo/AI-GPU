// SPDX-License-Identifier: Apache-2.0
#include <VX_types.h>
#include <vortex2.h>

#include <algorithm>
#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

#include "abi.hpp"
#include "dxa.hpp"

namespace {

using aigpu::Arguments;
using aigpu::Completion;
using aigpu::Fault;
using aigpu::kMagic;
using aigpu::kVersion;

static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__, "launcher requires little endian");

void require(bool condition, const std::string& message) {
  if (!condition) {
    throw std::runtime_error(message);
  }
}

void checked(vx_result_t code, const char* call) {
  if (code != VX_SUCCESS) {
    throw std::runtime_error(std::string(call) + " failed with Vortex code " + std::to_string(code));
  }
}

template <typename Handle, vx_result_t (*Release)(Handle)>
class Resource {
public:
  Resource() = default;
  Resource(const Resource&) = delete;
  Resource& operator=(const Resource&) = delete;

  ~Resource() {
    if (handle_) {
      auto result = Release(handle_);
      if (result != VX_SUCCESS) {
        std::fprintf(stderr, "cleanup failed with Vortex code %d\n", int(result));
      }
    }
  }

  Handle* initialize() {
    require(!handle_, "handle already initialized");
    return &handle_;
  }

  Handle get() const {
    require(handle_ != nullptr, "missing Vortex handle");
    return handle_;
  }

  void close() {
    auto current = get();
    handle_ = nullptr;
    checked(Release(current), "release");
  }

private:
  Handle handle_ = nullptr;
};

using Device = Resource<vx_device_h, vx_device_release>;
using Queue = Resource<vx_queue_h, vx_queue_release>;
using Module = Resource<vx_module_h, vx_module_release>;
using Kernel = Resource<vx_kernel_h, vx_kernel_release>;
using Buffer = Resource<vx_buffer_h, vx_buffer_release>;
using Event = Resource<vx_event_h, vx_event_release>;

class File {
public:
  File(const char* name, const char* mode)
      : name_(name)
      , file_(std::fopen(name, mode)) {
    require(file_ != nullptr, "cannot open " + name_);
  }

  File(const File&) = delete;
  File& operator=(const File&) = delete;

  ~File() {
    if (file_) {
      std::fclose(file_);
    }
  }

  uint32_t read_word() {
    uint32_t value = 0;
    read(&value, sizeof(value));
    return value;
  }

  void read(void* data, size_t bytes) {
    require(std::fread(data, 1, bytes, file_) == bytes, "short input in " + name_);
  }

  void finish_read() {
    require(std::fgetc(file_) == EOF && std::feof(file_) && !std::ferror(file_),
            "trailing or unreadable bytes in " + name_);
    close();
  }

  void write(const void* data, size_t bytes) {
    require(std::fwrite(data, 1, bytes, file_) == bytes, "short output to " + name_);
  }

  template <typename T>
  void scalar(T value) {
    static_assert(sizeof(T) == 4 || sizeof(T) == 8, "unexpected metric size");
    write(&value, sizeof(value));
  }

  void close() {
    auto current = file_;
    file_ = nullptr;
    require(std::fclose(current) == 0, "cannot close " + name_);
  }

private:
  std::string name_;
  std::FILE* file_;
};

struct Stage {
  uint32_t ordinal;
  uint32_t grid;
  uint32_t block;
  uint32_t items;
  uint32_t local_bytes;
  uint32_t first_completion;

  uint32_t threads() const {
    return grid * block;
  }

  std::string symbol() const {
    return "aigpu_stage_" + std::to_string(ordinal);
  }
};

struct Plan {
  uint32_t arena_bytes;
  uint32_t completions;
  bool serial;
  std::vector<Stage> stages;
  aigpu::DxaTable dxa;

  static Plan read() {
    File source("launch.bin", "rb");
    require(source.read_word() == kMagic && source.read_word() == kVersion,
            "invalid launch descriptor");
    Plan plan;
    plan.arena_bytes = source.read_word();
    plan.completions = source.read_word();
    const uint32_t count = source.read_word();
    const uint32_t mode = source.read_word();
    require(mode <= 3 && count > 0 && count <= 256, "invalid stage count or submission mode");
    plan.serial = (mode & 1u) != 0;
    require(plan.arena_bytes > 0 && plan.arena_bytes <= (256u << 20),
            "invalid arena size");
    require(plan.completions > 0 && plan.completions <= (1u << 20),
            "invalid completion capacity");
    uint32_t cursor = 0;
    for (uint32_t i = 0; i < count; ++i) {
      Stage s{source.read_word(), source.read_word(), source.read_word(),
              source.read_word(), source.read_word(), cursor};
      require(s.ordinal == i + 1 && s.grid > 0 && s.grid <= 1024,
              "invalid dispatch grid");
      require(s.block > 0 && s.block <= 64 && s.items > 0 && s.items <= (1u << 28),
              "invalid task extent");
      require(s.threads() <= plan.completions - cursor, "completion buffer too small");
      cursor += s.threads();
      plan.stages.push_back(s);
    }
    require(cursor == plan.completions, "incomplete launch plan");
    if (mode & 2u) {
      plan.dxa.read(source, count, plan.arena_bytes);
    }
    source.finish_read();
    return plan;
  }
};

uint64_t capability(vx_device_h device, uint32_t id) {
  uint64_t value = 0;
  checked(vx_device_query(device, id, &value), "device_query");
  return value;
}

struct Capabilities {
  uint32_t cores;
  uint32_t warps;
  uint32_t lanes;
  uint32_t issue_width;
  uint64_t local_bytes;
  uint64_t global_bytes;
  uint64_t isa;

  static Capabilities read(vx_device_h dev) {
    auto cores = capability(dev, VX_CAPS_NUM_CORES);
    auto warps = capability(dev, VX_CAPS_NUM_WARPS);
    auto lanes = capability(dev, VX_CAPS_NUM_THREADS);
    auto issue = capability(dev, VX_CAPS_ISSUE_WIDTH);
    require(cores == VX_CFG_NUM_CORES * VX_CFG_NUM_CLUSTERS && warps == VX_CFG_NUM_WARPS
              && lanes == VX_CFG_NUM_THREADS && issue == VX_CFG_ISSUE_WIDTH,
            "runtime topology differs from the configured application");
    auto isa = capability(dev, VX_CAPS_ISA_FLAGS);
    require(VX_ISA_ARCH(isa) == 64 && (isa & VX_ISA_STD_F) != 0,
            "expected the RV64 floating-point profile");
    return {uint32_t(cores), uint32_t(warps), uint32_t(lanes), uint32_t(issue),
            capability(dev, VX_CAPS_LOCAL_MEM_SIZE), capability(dev, VX_CAPS_GLOBAL_MEM_SIZE), isa};
  }

  void check(const Plan& plan) const {
    require(plan.dxa.empty() || (isa & VX_ISA_EXT_DXA), "runtime does not support DXA");
    require(plan.arena_bytes + sizeof(Completion) * plan.completions <= global_bytes,
            "program exceeds available device memory");
    for (const auto& stage : plan.stages) {
      require(stage.block % lanes == 0 && stage.block <= lanes * warps,
              "incompatible CTA width");
      require(stage.local_bytes <= local_bytes, "insufficient local memory");
    }
  }

  void record(File& out) const {
    out.scalar(cores);
    out.scalar(warps);
    out.scalar(lanes);
    out.scalar(issue_width);
    out.scalar(local_bytes);
    out.scalar(global_bytes);
    out.scalar(isa);
  }
};

void wait(const Event& event) {
  // The parent supervises the complete simulator process with a wall deadline.
  checked(vx_event_wait_value(event.get(), 1, VX_TIMEOUT_INFINITE), "event_wait_value");
}

uint64_t upload(Device& device, Queue& queue, Buffer& buffer,
                const void* data, uint64_t bytes) {
  checked(vx_buffer_create(device.get(), bytes, VX_MEM_READ_WRITE, buffer.initialize()),
          "buffer_create");
  uint64_t address = 0;
  checked(vx_buffer_address(buffer.get(), &address), "buffer_address");
  Event event;
  checked(vx_enqueue_write(queue.get(), buffer.get(), 0, data, bytes, 0, nullptr, event.initialize()),
          "enqueue_write");
  wait(event);
  event.close();
  return address;
}

void download(Queue& queue, Buffer& buffer, void* output, uint64_t bytes) {
  Event event;
  checked(vx_enqueue_read(queue.get(), output, buffer.get(), 0, bytes, 0, nullptr, event.initialize()),
          "enqueue_read");
  wait(event);
  event.close();
}

struct Launches {
  explicit Launches(size_t count)
      : kernels(count)
      , arguments(count)
      , launches(count)
      , starts(count + 1)
      , entries(count) {
  }

  void prepare(const Plan& plan, Module& module, uint64_t arena, uint64_t status) {
    for (size_t i = 0; i < plan.stages.size(); ++i) {
      const Stage& s = plan.stages[i];
      checked(vx_module_get_kernel(module.get(), s.symbol().c_str(), kernels[i].initialize()),
              "module_get_kernel");
      checked(vx_kernel_address(kernels[i].get(), &entries[i]), "kernel_address");
      arguments[i] = {arena, status + s.first_completion * sizeof(Completion),
                      s.ordinal, s.threads(), s.items, plan.arena_bytes};
      auto& info = launches[i];
      info = vx_launch_info_t{};
      info.struct_size = sizeof(info);
      info.kernel = kernels[i].get();
      info.args_host = &arguments[i];
      info.args_size = sizeof(Arguments);
      info.ndim = 1;
      info.grid_dim[0] = s.grid;
      info.block_dim[0] = s.block;
      info.lmem_size = s.local_bytes;
      starts[i] = static_cast<uint32_t>(commands.size());
      plan.dxa.prepare(i, s.local_bytes, arena, commands);
      vx_command_t command{};
      command.type = VX_COMMAND_LAUNCH;
      command.data.launch = &info;
      commands.push_back(command);
    }
    starts.back() = static_cast<uint32_t>(commands.size());
  }

  std::vector<Kernel> kernels;
  std::vector<Arguments> arguments;
  std::vector<vx_launch_info_t> launches;
  std::vector<uint32_t> starts;
  std::vector<vx_command_t> commands;
  std::vector<uint64_t> entries;
};

void run_batch(Device& device, Queue& queue, const Capabilities& caps,
               const Launches& commands, uint32_t first, uint32_t count,
               bool serial, File& metrics) {
  Event event;
  const uint32_t begin = commands.starts[first];
  const uint32_t end = commands.starts[first + count];
  // The SimX CP supports a single QMD command per launch. Reserve one
  // additional automatic flush per launch in the 64 KiB command ring.
  constexpr uint32_t ring_entries = (64u << 10) / 64u;
  require(end - begin + count <= ring_entries, "batch exceeds CP ring, use serial mode");
  if (serial && end == begin + 1) {
    checked(vx_enqueue_launch(queue.get(), &commands.launches[first], 0, nullptr, event.initialize()),
            "enqueue_launch");
  } else {
    checked(vx_enqueue_commands(queue.get(), &commands.commands[begin], end - begin,
                                0, nullptr, event.initialize()), "enqueue_commands");
  }
  wait(event);
  vx_profile_info_t profile{};
  checked(vx_event_get_profiling(event.get(), &profile), "event_get_profiling");
  event.close();
  metrics.scalar(first + 1);
  metrics.scalar(count);
  metrics.scalar(profile.queued_ns);
  metrics.scalar(profile.submit_ns);
  metrics.scalar(profile.start_ns);
  metrics.scalar(profile.end_ns);
  for (uint32_t core = 0; core < caps.cores; ++core) {
    uint64_t cycles = 0;
    uint64_t retired = 0;
    checked(vx_device_mpm_query(device.get(), VX_DCR_MPM_CLASS_BASE, VX_CSR_MCYCLE,
                                core, &cycles), "query_mcycle");
    checked(vx_device_mpm_query(device.get(), VX_DCR_MPM_CLASS_BASE, VX_CSR_MINSTRET,
                                core, &retired), "query_minstret");
    metrics.scalar(cycles);
    metrics.scalar(retired);
  }
}

void verify_completions(const Plan& plan, const std::vector<Completion>& done) {
  for (const auto& stage : plan.stages) {
    for (uint32_t lane = 0; lane < stage.threads(); ++lane) {
      const auto& record = done[stage.first_completion + lane];
      uint32_t work = lane < stage.items ? 1 + (stage.items - 1 - lane) / stage.threads() : 0;
      require(record.ordinal == stage.ordinal && record.work == work,
              "incomplete kernel " + stage.symbol() + " at thread " + std::to_string(lane));
      if (record.fault != Fault::none) {
        require(record.position < stage.items && record.position % stage.threads() == lane,
                "invalid fault location");
        throw std::runtime_error(stage.symbol() + " device fault "
                                 + std::to_string(uint32_t(record.fault))
                                 + " at logical item " + std::to_string(record.position));
      }
      require(record.position == 0, "unexpected success position");
    }
  }
}

void execute() {
  const char* driver = std::getenv("VORTEX_DRIVER");
  require(driver && std::strcmp(driver, "simx") == 0, "launcher requires VORTEX_DRIVER=simx");
  auto plan = Plan::read();
  std::vector<uint8_t> arena(plan.arena_bytes);
  std::vector<Completion> done(plan.completions);
  const size_t done_bytes = done.size() * sizeof(Completion);
  File source("initial.bin", "rb");
  source.read(arena.data(), arena.size());
  source.finish_read();

  Device device;
  Queue queue;
  Buffer storage;
  Buffer status;
  Module module;
  Launches launches(plan.stages.size());
  checked(vx_device_open(0, device.initialize()), "device_open");
  auto caps = Capabilities::read(device.get());
  caps.check(plan);
  vx_queue_info_t info{sizeof(info), nullptr, VX_QUEUE_PRIORITY_NORMAL, VX_QUEUE_PROFILING_ENABLE};
  checked(vx_queue_create(device.get(), &info, queue.initialize()), "queue_create");
  auto arena_addr = upload(device, queue, storage, arena.data(), arena.size());
  auto status_addr = upload(device, queue, status, done.data(), done_bytes);
  checked(vx_module_load_file(device.get(), "device.vxbin", module.initialize()), "module_load_file");
  launches.prepare(plan, module, arena_addr, status_addr);

  File metrics("metrics.bin", "wbx");
  const uint32_t count = static_cast<uint32_t>(plan.stages.size());
  const uint32_t batches = plan.serial ? count : 1u;
  metrics.scalar(kMagic);
  metrics.scalar(kVersion);
  metrics.scalar(count);
  metrics.scalar(batches);
  caps.record(metrics);
  for (auto pc : launches.entries) {
    metrics.scalar(pc);
  }
  for (uint32_t batch = 0; batch < batches; ++batch) {
    run_batch(device, queue, caps, launches, batch, plan.serial ? 1u : count,
              plan.serial, metrics);
  }
  metrics.close();

  download(queue, status, done.data(), done_bytes);
  File progress("done.bin", "wbx");
  progress.write(done.data(), done_bytes);
  progress.close();
  verify_completions(plan, done);
  download(queue, storage, arena.data(), arena.size());
  checked(vx_queue_finish(queue.get(), VX_TIMEOUT_INFINITE), "queue_finish");
  for (auto& kernel : launches.kernels) {
    kernel.close();
  }
  module.close();
  status.close();
  storage.close();
  queue.close();
  device.close();

  File result("returned.bin", "wbx");
  result.write(arena.data(), arena.size());
  result.close();
}

} // namespace

int main() {
  try {
    execute();
    return 0;
  } catch (const std::exception& error) {
    std::fprintf(stderr, "aigpu-cc launcher error: %s\n", error.what());
    return 1;
  }
}
