// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "profile.hpp"

#include <aigpu/graph.h>
#include <aigpu/graph.hpp>

#include <atomic>

namespace aigpu::b2::capi {

// Mutable C++ builders are single-caller. Use a nonblocking guard even
// for queries so reentrant callback destructors cannot deadlock or read a
// builder partway through a mutation.
template <typename T>
struct Builder {
  template <typename... Args>
  explicit Builder(Args&&... args) noexcept(std::is_nothrow_constructible_v<T, Args...>)
      : value(std::forward<Args>(args)...) {}

  T value;
  std::atomic_flag busy = ATOMIC_FLAG_INIT;
};

template <typename T>
class Edit final {
public:
  explicit Edit(aigpuHandle handle)
      : object_(get<Builder<T>>(handle)) {
    require(!object_->busy.test_and_set(std::memory_order_acquire),
            Code::busy, "builder already in use");
  }

  Edit(const Edit&) = delete;
  Edit& operator=(const Edit&) = delete;

  ~Edit() {
    object_->busy.clear(std::memory_order_release);
  }

  T* operator->() {
    return &object_->value;
  }

private:
  std::shared_ptr<Builder<T>> object_;
};

struct PlanSnapshot {
  GraphInfo info;
  std::string dot;
};

using GraphBuilder = Builder<Graph>;
using CaptureBuilder = Builder<Capture>;

template <> inline constexpr auto object_type<GraphBuilder> = aigpuObjectType(AIGPU_TYPE_GRAPH);
template <> inline constexpr auto object_type<Node> = aigpuObjectType(AIGPU_TYPE_NODE);
template <> inline constexpr auto object_type<Executable> = aigpuObjectType(AIGPU_TYPE_GRAPH_EXEC);
template <> inline constexpr auto object_type<GraphRun> = aigpuObjectType(AIGPU_TYPE_GRAPH_RUN);
template <> inline constexpr auto object_type<PlanSnapshot> = aigpuObjectType(AIGPU_TYPE_GRAPH_PLAN);
template <> inline constexpr auto object_type<GraphProfile> = aigpuObjectType(AIGPU_TYPE_GRAPH_PROFILE);
template <> inline constexpr auto object_type<CaptureBuilder> = aigpuObjectType(AIGPU_TYPE_CAPTURE);

} // namespace aigpu::b2::capi
