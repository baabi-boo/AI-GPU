// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../../aigpu_blas/engine.hpp"
#include "../resources.hpp"

namespace aigpu::flash::native::calls {

using blas::device::Engine;
using blas::device::Outcome;

namespace detail {

/// The caller owns the typed stack request. The non-template boundary
/// invokes it synchronously, inside the common exception handler and,
/// for native launches, while holding the session gate.
enum class Target : uint8_t { host, device };
using Operation = Outcome (*)(void*, Engine*, uint64_t, Resources*);

int32_t invoke(const char* name, Target target, void* handle, void* request,
               Operation operation) noexcept;

template <typename Action>
int32_t submit(const char* name, Target target, void* handle, bool valid, Action action) noexcept {
  return invoke(name, target, handle, valid ? &action : nullptr,
                [](void* request, Engine* engine, uint64_t bytes, Resources*) {
    return (*static_cast<Action*>(request))(engine, bytes);
  });
}

} // namespace detail

/// Borrow the session's extension registry only within this synchronous
/// action. Native eviction and session teardown use the same gate.
template <typename Action>
int32_t resident(const char* name, void* handle, bool valid, Action action) noexcept {
  return detail::invoke(name, detail::Target::device, handle, valid ? &action : nullptr,
                        [](void* request, Engine* engine, uint64_t bytes, Resources* resources) {
    return (*static_cast<Action*>(request))(*engine, bytes, *resources);
  });
}

template <typename Config, typename Sizes>
int32_t requirements(const char* name, const Config* shape, Sizes* sizes,
                     Outcome (*describe)(const Config&, Sizes&)) noexcept {
  return detail::submit(name, detail::Target::host, nullptr, shape && sizes && describe,
                        [&](Engine*, uint64_t) {
    return describe(*shape, *sizes);
  });
}

template <typename Config, typename Arrays>
int32_t host(const char* name, const Config* shape, const Arrays* arrays, uint32_t workers,
             Outcome (*execute)(const Config&, Arrays, uint32_t)) noexcept {
  return detail::submit(name, detail::Target::host, nullptr, shape && arrays && execute,
                        [&](Engine*, uint64_t) {
    return execute(*shape, *arrays, workers);
  });
}

template <typename Config, typename Arrays>
int32_t run(const char* name, void* handle, const Config* shape, const Arrays* arrays,
            Outcome (*execute)(Engine&, uint64_t, const Config&, Arrays)) noexcept {
  return detail::submit(name, detail::Target::device, handle, shape && arrays && execute,
                        [&](Engine* engine, uint64_t bytes) {
    return execute(*engine, bytes, *shape, *arrays);
  });
}

} // namespace aigpu::flash::native::calls
