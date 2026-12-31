// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <aigpu/native.hpp>

#include <cstring>

namespace aigpu::ccl::owner {

namespace {

namespace native = aigpu::b2::native;
using b2::Mode;

void checked(bool condition, const char* message) {
  require(condition, AIGPU_CCL_INTERNAL_ERROR, message);
}

template <typename T>
std::size_t bytes(const std::vector<T>& values) {
  return values.size() * sizeof(T);
}

/// Queries, cursors, filters and heaps stay on one device. One
/// reusable table buffer receives a consecutive tile for each launch.
struct Resident {
  native::Queue queue;
  native::Buffer input;
  native::Buffer filters;
  native::Buffer cursors;
  native::Buffer heap;
  native::Buffer tile;
  native::Geometry geometry;
};

class Simulator final : public Executor {
public:
  Simulator(const Options& options, const native::Image& image)
      : block_(options.block_threads)
      , device_(native::Device::open("simx")) {
    auto caps = device_.capabilities();
    require(caps.xlen == 64 && caps.supports(VX_ISA_STD_F | VX_ISA_STD_D),
            AIGPU_CCL_UNSUPPORTED, "owner scan requires RV64 with FP32 and FP64");
    native::occupancy(caps, native::Geometry::cover({1}, {block_}));
    kernel_ = device_.load(image).kernel("aigpu_rank_owner_v1");
  }

  void prepare(const Storage& storage, const Plan& plan, Layout layout, Receipt& info) override {
    checked(!resident_, "owner buffers still resident at begin");
    auto group = std::make_unique<Resident>();
    const auto count = static_cast<uint32_t>(storage.cursors.size());
    auto width = storage.queries.size() / count / layout.query_bytes();
    auto tile_bytes = std::size_t{plan.maximum_tile} * width * layout.table_bytes();
    group->geometry = native::Geometry::cover({count}, {block_});
    native::occupancy(device_.capabilities(), group->geometry);
    native::QueueOptions options;
    options.capacity = 1;
    options.staging_bytes = std::max<std::size_t>(plan.host_bytes, sizeof(abi::Job));
    group->queue = device_.queue(options);
    group->input = device_.allocate(bytes(storage.queries));
    group->cursors = device_.allocate(bytes(storage.cursors));
    group->heap = device_.allocate(bytes(storage.reply));
    group->tile = device_.allocate(tile_bytes);
    if (!storage.exclusions.empty()) {
      group->filters = device_.allocate(bytes(storage.exclusions));
    }
    uint64_t total = group->input.size() + group->cursors.size() + group->heap.size()
                   + group->tile.size() + group->filters.size();
    checked(total == plan.device_bytes, "resident bytes differ from estimate");
    write(*group, group->input, storage.queries.data(), info);
    write(*group, group->cursors, storage.cursors.data(), info);
    if (!storage.exclusions.empty()) {
      write(*group, group->filters, storage.exclusions.data(), info);
    }
    resident_ = std::move(group);
  }

  void push(abi::Job job, const void* tile, std::size_t size, Receipt& info) override {
    auto& group = *resident_;
    auto region = group.tile.slice(0, size);
    write(group, region, tile, info);
    auto params = native::Params::copy(job);
    params.bind(offsetof(abi::Job, queries), group.input, Mode::read)
          .bind(offsetof(abi::Job, values), region, Mode::read)
          .bind(offsetof(abi::Job, cursors), group.cursors, Mode::read_write)
          .bind(offsetof(abi::Job, output), group.heap, Mode::read_write);
    if (job.blocked) {
      params.bind(offsetof(abi::Job, exclusions), group.filters, Mode::read);
    }
    native::Launch launch(kernel_, group.geometry, std::move(params));
    auto complete = group.queue.launch(launch);
    complete.wait();
    device_.collect();
    info.issued_threads += launch.occupancy().grid_threads;
    ++info.launches;
  }

  void finish(Storage& storage, Receipt& info) override {
    auto& group = *resident_;
    read(group, group.cursors, storage.cursors, info);
    // An older image can reject a typed schema before it writes any
    // heap entries. Check progress before reading those buffers.
    for (const auto& cursor : storage.cursors) {
      require(cursor.issue == abi::Issue::success && cursor.pushes == info.launches,
              AIGPU_CCL_CORRUPT_MESSAGE, "owner image did not complete every query");
    }
    read(group, group.heap, storage.reply, info);
    group.queue.finish();
    auto recorded = group.queue.stats();
    checked(!recorded.in_flight && !recorded.failed && recorded.retired == recorded.submitted,
            "owner queue did not retire every command");
    checked(recorded.launches == info.launches && recorded.host_to_device == info.upload_bytes
              && recorded.device_to_host == info.download_bytes, "owner queue accounting mismatch");
  }

  void clear() noexcept override {
    resident_.reset();
  }

private:
  void write(Resident& target, const native::Buffer& buffer, const void* src, Receipt& info) {
    target.queue.write(buffer, src, buffer.size()).wait();
    device_.collect();
    info.upload_bytes += buffer.size();
  }

  template <typename T>
  void read(Resident& target, const native::Buffer& buffer, std::vector<T>& output, Receipt& info) {
    auto staged = target.queue.read(buffer);
    const auto& data = staged.get();
    checked(data.size() == bytes(output), "readback size mismatch");
    std::memcpy(output.data(), data.data(), data.size());
    device_.collect();
    info.download_bytes += data.size();
  }

  uint32_t block_;
  native::Device device_;
  native::Kernel kernel_;
  std::unique_ptr<Resident> resident_;
};

} // namespace

std::unique_ptr<Executor> simulator(const Options& options) {
  return std::make_unique<Simulator>(options, native::Image::read(options.image));
}

} // namespace aigpu::ccl::owner
