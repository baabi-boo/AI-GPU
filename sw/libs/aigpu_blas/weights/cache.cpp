// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "image.hpp"
#include "../../aigpu_flash/calls/adapter.hpp"

#include <mutex>
#include <vector>

namespace aigpu::blas::weights::native {
namespace {

using Info = aigpu_weight_cache_info;
using flash::native::Resources;
namespace calls = flash::native::calls;

/// Share one monotonically increasing sequence between the host
/// catalog and every successive device session. Never recycle an
/// identifier, even if an upload subsequently fails.
bool reserve(uint64_t& next) {
  static std::mutex guard;
  static uint64_t issued = 0;
  std::lock_guard<std::mutex> lock(guard);
  if (issued == UINT64_MAX) {
    return false;
  }
  next = ++issued;
  return true;
}

void increment(uint64_t& counter, uint64_t amount) {
  counter += kernels::minimum(UINT64_MAX - counter, amount);
}

struct Image {
  Shape shape{};
  Buffer storage;
  std::vector<uint8_t> local;
  wmma::detail::Allocation resident;
  bool reused = false;

  Outcome copy(Engine* engine, Span<const uint8_t> image) {
    if (!engine) {
      local.assign(image.data, image.data + image.size);
      storage = {reinterpret_cast<uintptr_t>(local.data()), local.size()};
      return {};
    }
    auto context = engine->context();
    auto outcome = resident.allocate(context, image.size);
    if (outcome.success()) {
      outcome = resident.write(context, 0, image.data, image.size, Stage::upload);
    }
    if (outcome.success()) {
      storage = resident.buffer();
    }
    return outcome;
  }
};

/// The owner serializes all methods through the native session gate
/// or a host-only mutex. A successful erase therefore waits for any
/// in-flight synchronous projection on that token.
class Catalog final : public flash::native::Resource {
public:
  uint64_t retained() const noexcept override {
    return info_.bytes;
  }

  Info info() const {
    return info_;
  }

  Outcome insert(Engine* engine, uint64_t budget, const void* image,
                 uint64_t bytes, uint64_t* destination) {
    if (bytes > PTRDIFF_MAX || bytes > UINT64_MAX - retained()) {
      return {Status::overflow, Stage::validate};
    }
    if (bytes > budget) {
      return {Status::insufficient_storage, Stage::allocate};
    }
    Span<const uint8_t> source{static_cast<const uint8_t*>(image), static_cast<size_t>(bytes)};
    Status status = detail::exact(destination, 1, 1);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    if (detail::range(destination, 1).overlaps(source.region(source.size))) {
      return {Status::overlap, Stage::validate};
    }
    Shape shape;
    Sizes sizes;
    status = inspect(source, shape, sizes);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    uint64_t key;
    if (!reserve(key)) {
      return {Status::overflow, Stage::allocate};
    }
    auto next = std::make_unique<Image>();
    next->shape = shape;
    Outcome outcome = next->copy(engine, source);
    if (!outcome.success()) {
      return outcome;
    }
    if (!images_.emplace(key, std::move(next)).second) {
      return {Status::wrong_order, Stage::publish};
    }
    info_.bytes += bytes;
    ++info_.images;
    *destination = key;
    return {};
  }

  Outcome release(uint64_t token) {
    auto found = images_.find(token);
    if (found == images_.end()) {
      return {Status::wrong_order, Stage::validate};
    }
    info_.bytes -= found->second->storage.bytes;
    --info_.images;
    images_.erase(found);
    return {};
  }

  Outcome project(Engine* engine, uint64_t budget, uint64_t token, const Job& job,
                  Arrays arrays, uint32_t workers) {
    auto found = images_.find(token);
    if (found == images_.end()) {
      return {Status::wrong_order, Stage::validate};
    }
    Image& entry = *found->second;
    if (!matching(job.weight, entry.shape)) {
      return {Status::invalid_shape, Stage::validate};
    }
    Outcome outcome = engine ? run(*engine, budget, entry.storage, job, arrays)
                             : host(entry.storage, job, arrays, workers);
    if (outcome.success()) {
      increment(info_.successful_calls, 1);
      if (entry.reused) {
        increment(info_.avoided_bytes, entry.storage.bytes);
      }
      entry.reused = true;
    }
    return outcome;
  }

private:
  std::map<uint64_t, std::unique_ptr<Image>> images_;
  Info info_{};
};

Catalog& host_catalog() {
  static Catalog entries;
  return entries;
}

std::mutex host_gate;

template <typename Action>
int32_t locked(const char* name, bool valid, Action action) noexcept {
  return calls::detail::submit(name, calls::detail::Target::host, nullptr, valid,
                               [&](Engine*, uint64_t) {
    std::lock_guard<std::mutex> lock(host_gate);
    return action(host_catalog());
  });
}

template <typename Action>
int32_t device(const char* name, void* handle, bool valid, Action action) noexcept {
  return calls::resident(name, handle, valid, [&](Engine& engine, uint64_t budget, Resources& registry) {
    return action(registry.get<Catalog>(), engine, budget);
  });
}

} // namespace
} // namespace aigpu::blas::weights::native

using namespace aigpu::blas::weights::native;

extern "C" int32_t aigpu_weight_load_host(const void* image, uint64_t bytes, uint64_t* token) {
  return locked("host weight copy", image && token, [&](Catalog& cache) {
    return cache.insert(nullptr, UINT64_MAX, image, bytes, token);
  });
}

extern "C" int32_t aigpu_weight_load_run(void* handle, const void* image,
                                        uint64_t bytes, uint64_t* token) {
  return device("weight upload", handle, image && token,
                [&](Catalog& cache, Engine& engine, uint64_t budget) {
    return cache.insert(&engine, budget, image, bytes, token);
  });
}

extern "C" int32_t aigpu_weight_release_host(uint64_t token) {
  return locked("release host weight", token != 0, [&](Catalog& cache) {
    return cache.release(token);
  });
}

extern "C" int32_t aigpu_weight_release_run(void* handle, uint64_t token) {
  return device("release weight", handle, token != 0, [&](Catalog& cache, Engine&, uint64_t) {
    return cache.release(token);
  });
}

extern "C" int32_t aigpu_weight_cache_host(aigpu_weight_cache_info* info) {
  return locked("host weights", info, [&](Catalog& cache) -> Outcome {
    *info = cache.info();
    return {};
  });
}

extern "C" int32_t aigpu_weight_cache_run(void* handle, aigpu_weight_cache_info* info) {
  return device("device weights", handle, info, [&](Catalog& cache, Engine&, uint64_t) -> Outcome {
    *info = cache.info();
    return {};
  });
}

extern "C" int32_t aigpu_weight_host(uint64_t token, const aigpu_weight_job* job,
                                    const aigpu_weight_arrays* arrays, uint32_t workers) {
  return locked("host frozen projection", token && job && arrays, [&](Catalog& cache) {
    return cache.project(nullptr, UINT64_MAX, token, *job, *arrays, workers);
  });
}

extern "C" int32_t aigpu_weight_run(void* handle, uint64_t token, const aigpu_weight_job* job,
                                   const aigpu_weight_arrays* arrays) {
  return device("frozen projection", handle, token && job && arrays,
                [&](Catalog& cache, Engine& engine, uint64_t budget) {
    return cache.project(&engine, budget, token, *job, *arrays, 0);
  });
}
