// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cstdio>
#include <exception>
#include <unordered_map>

#ifdef AIGPU_CCL_OWNER_NATIVE
#include <aigpu/runtime.hpp>
#endif

namespace aigpu::ccl::owner {

namespace {

thread_local char diagnostic[512]{};

aigpuCclStatus report(aigpuCclStatus status, const char* reason) noexcept {
  std::snprintf(diagnostic, sizeof(diagnostic), "%s", reason);
  return status;
}

#ifdef AIGPU_CCL_OWNER_NATIVE
aigpuCclStatus status(b2::Code code) {
  switch (code) {
  case b2::Code::out_of_memory:
    return AIGPU_CCL_NO_MEMORY;
  case b2::Code::timeout:
    return AIGPU_CCL_TIMEOUT;
  case b2::Code::queue_full:
  case b2::Code::busy:
    return AIGPU_CCL_INVALID_ORDER;
  case b2::Code::malformed_data:
    return AIGPU_CCL_CORRUPT_MESSAGE;
  case b2::Code::invalid_argument:
  case b2::Code::out_of_range:
    return AIGPU_CCL_INVALID_ARGUMENT;
  case b2::Code::not_supported:
    return AIGPU_CCL_UNSUPPORTED;
  default:
    return AIGPU_CCL_INTERNAL_ERROR;
  }
}
#endif

template <class Action>
aigpuCclStatus invoke(Action action) noexcept {
  try {
    action();
    diagnostic[0] = 0;
    return AIGPU_CCL_OK;
  } catch (const Fault& issue) {
    return report(issue.status, issue.message);
#ifdef AIGPU_CCL_OWNER_NATIVE
  } catch (const b2::Error& issue) {
    return report(status(issue.code()), issue.what());
#endif
  } catch (const std::bad_alloc&) {
    return report(AIGPU_CCL_NO_MEMORY, "owner allocation failed");
  } catch (const std::exception& issue) {
    return report(AIGPU_CCL_INTERNAL_ERROR, issue.what());
  } catch (...) {
    return report(AIGPU_CCL_INTERNAL_ERROR, "unexpected owner error");
  }
}

using Handle = std::shared_ptr<Engine>;

class Engines {
public:
  uint64_t publish(Handle engine) {
    std::lock_guard<std::mutex> lock(mutex_);
    require(serial_ != limit_, AIGPU_CCL_RESOURCE_LIMIT, "owner handle namespace exhausted");
    uint64_t number = ++serial_;
    live_.emplace(number, std::move(engine));
    return number;
  }

  Handle get(uint64_t number) {
    std::lock_guard<std::mutex> lock(mutex_);
    auto found = live_.find(number);
    require(found != live_.end(), AIGPU_CCL_INVALID_HANDLE, "invalid owner engine");
    return found->second;
  }

  void close(uint64_t number) {
    // An already admitted call has its own engine reference. Retire
    // the identifier immediately and destroy the engine unlocked.
    decltype(live_)::node_type removed;
    {
      std::lock_guard<std::mutex> lock(mutex_);
      removed = live_.extract(number);
      require(!removed.empty(), AIGPU_CCL_INVALID_HANDLE, "owner engine already closed");
    }
  }

private:
#ifdef AIGPU_CCL_OWNER_NATIVE
  static constexpr uint64_t tag = UINT64_C(0xd300000000000000);
#else
  static constexpr uint64_t tag = UINT64_C(0xd200000000000000);
#endif
  static constexpr uint64_t limit_ = tag | UINT64_C(0x00ffffffffffffff);
  std::mutex mutex_;
  uint64_t serial_ = tag;
  std::unordered_map<uint64_t, Handle> live_;
};

Engines& engines() {
  static Engines table;
  return table;
}

Layout encoding(uint32_t queries, uint32_t table) {
  require(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__, AIGPU_CCL_UNSUPPORTED,
          "typed scans require a little-endian host");
  Layout result;
  argument(result.assign(queries, table), "unknown owner scalar type");
  return result;
}

uint64_t fp32_bytes(const float* data, uint64_t count) {
  span(data, count, "invalid FP32 owner matrix");
  return count * sizeof(float);
}

} // namespace
} // namespace aigpu::ccl::owner

using namespace aigpu::ccl::owner;

uint32_t aigpuCclOwnerVersion() {
  return AIGPU_CCL_OWNER_VERSION;
}

uint32_t aigpuCclOwnerBackends() {
#ifdef AIGPU_CCL_OWNER_NATIVE
  return AIGPU_CCL_OWNER_HOST | AIGPU_CCL_OWNER_SIMX;
#else
  return AIGPU_CCL_OWNER_HOST;
#endif
}

const char* aigpuCclOwnerLastError() {
  return diagnostic;
}

aigpuCclStatus aigpuCclOwnerDefaults(uint32_t backend, Options* options) {
  return invoke([&] {
    output(options, "missing options output");
    argument(backend == AIGPU_CCL_OWNER_HOST || backend == AIGPU_CCL_OWNER_SIMX,
             "unknown execution backend");
    Options defaults{};
    defaults.struct_size = sizeof(defaults);
    defaults.backend = backend;
    defaults.block_threads = 1;
    defaults.host_bytes = UINT64_C(256) << 20;
    defaults.products = UINT64_C(1) << 26;
    if (backend == AIGPU_CCL_OWNER_SIMX) {
      defaults.device_bytes = UINT64_C(256) << 20;
    }
    *options = defaults;
  });
}

aigpuCclStatus aigpuCclOwnerOpen(const Options* options, aigpuCclOwner* engine) {
  return invoke([&] {
    span(options, 1, "missing owner options");
    output(engine, "missing engine output");
    *engine = engines().publish(std::make_shared<Engine>(*options));
  });
}

aigpuCclStatus aigpuCclOwnerClose(aigpuCclOwner engine) {
  return invoke([&] { engines().close(engine); });
}

aigpuCclStatus aigpuCclOwnerEstimate(aigpuCclOwner engine, const Shape* shape, Plan* plan) {
  return invoke([&] {
    span(shape, 1, "missing owner shape");
    output(plan, "missing estimate output");
    *plan = engines().get(engine)->plan(*shape, {});
  });
}

aigpuCclStatus aigpuCclOwnerBegin(aigpuCclOwner engine, const Shape* shape,
                                 const Input* input, aigpuCclOwnerToken* token) {
  return invoke([&] {
    span(shape, 1, "missing owner shape");
    span(input, 1, "missing owner inputs");
    output(token, "missing token output");
    auto session = engines().get(engine);
    auto bytes = fp32_bytes(input->queries, input->query_elements);
    TypedInput source{input->queries, input->offsets, input->exclusions, bytes,
                      input->offset_elements, input->excluded_elements};
    *token = session->begin(*shape, source, {});
  });
}

aigpuCclStatus aigpuCclOwnerInspect(aigpuCclOwner engine, aigpuCclOwnerToken token,
                                   Progress* progress) {
  return invoke([&] {
    output(progress, "missing progress output");
    *progress = engines().get(engine)->inspect(token);
  });
}

aigpuCclStatus aigpuCclOwnerPush(aigpuCclOwner engine, aigpuCclOwnerToken token,
                                uint32_t first, uint32_t rows, const float* values,
                                uint64_t elements) {
  return invoke([&] {
    engines().get(engine)->push(token, first, rows, AIGPU_CCL_F32, values,
                                fp32_bytes(values, elements));
  });
}

aigpuCclStatus aigpuCclOwnerFinish(aigpuCclOwner engine, aigpuCclOwnerToken token,
                                  Pair* output, uint64_t pairs, Receipt* receipt) {
  return invoke([&] { engines().get(engine)->finish(token, output, pairs, receipt); });
}

aigpuCclStatus aigpuCclOwnerCancel(aigpuCclOwner engine, aigpuCclOwnerToken token) {
  return invoke([&] { engines().get(engine)->cancel(token); });
}

aigpuCclStatus aigpuCclOwnerEstimateTyped(aigpuCclOwner engine, const Shape* shape,
                                         uint32_t query_type, uint32_t table_type, Plan* plan) {
  return invoke([&] {
    span(shape, 1, "missing owner shape");
    output(plan, "missing estimate output");
    *plan = engines().get(engine)->plan(*shape, encoding(query_type, table_type));
  });
}

aigpuCclStatus aigpuCclOwnerBeginTyped(aigpuCclOwner engine, const Shape* shape,
                                      uint32_t query_type, uint32_t table_type,
                                      const TypedInput* input, aigpuCclOwnerToken* token) {
  return invoke([&] {
    span(shape, 1, "missing owner shape");
    span(input, 1, "missing typed owner inputs");
    output(token, "missing token output");
    *token = engines().get(engine)->begin(*shape, *input, encoding(query_type, table_type));
  });
}

aigpuCclStatus aigpuCclOwnerPushTyped(aigpuCclOwner engine, aigpuCclOwnerToken token,
                                     uint32_t first, uint32_t rows, uint32_t table_type,
                                     const void* values, uint64_t bytes) {
  return invoke([&] {
    encoding(AIGPU_CCL_F32, table_type);
    engines().get(engine)->push(token, first, rows, table_type, values, bytes);
  });
}
