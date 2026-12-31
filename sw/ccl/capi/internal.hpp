// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl.h>
#include <aigpu/ccl/tensor.hpp>
#ifdef AIGPU_CCL_DISTRIBUTED
#include <aigpu/ccl_transport.h>
#include <aigpu/ccl/process.hpp>
#endif
#include "../src/common.hpp"

#include <cstring>
#include <mutex>
#include <variant>

namespace aigpu::ccl::capi {

using detail::require;

static_assert(max_ranks == AIGPU_CCL_MAX_RANKS);
static_assert(max_dimensions == AIGPU_CCL_MAX_DIMENSIONS);
static_assert(every_rank == AIGPU_CCL_EVERY_RANK);

// Wire-facing values are checked at the API boundary before narrowing.
// A C++ enum reorder must never silently reinterpret a client request.
template <typename T, typename... Values>
constexpr bool ordinal(T first, Values... tail) {
  const std::uint32_t tags[]{static_cast<std::uint32_t>(first), static_cast<std::uint32_t>(tail)...};
  for (std::size_t index = 0; index < sizeof...(tail) + 1; ++index) {
    if (tags[index] != index) {
      return false;
    }
  }
  return true;
}

static_assert(ordinal(Type::f32, Type::f16, Type::bf16, Type::e4m3fn, Type::e5m2, Type::i8));
static_assert(ordinal(AIGPU_CCL_F32, AIGPU_CCL_F16, AIGPU_CCL_BF16, AIGPU_CCL_E4M3FN,
                      AIGPU_CCL_E5M2, AIGPU_CCL_I8));
static_assert(ordinal(Reduction::sum, Reduction::product, Reduction::minimum,
                      Reduction::maximum, Reduction::mean));
static_assert(ordinal(AIGPU_CCL_SUM, AIGPU_CCL_PRODUCT, AIGPU_CCL_MINIMUM,
                      AIGPU_CCL_MAXIMUM, AIGPU_CCL_MEAN));
static_assert(ordinal(Overflow::saturate, Overflow::reject));
static_assert(ordinal(AIGPU_CCL_SATURATE, AIGPU_CCL_REJECT));
static_assert(ordinal(Operation::all_reduce, Operation::reduce, Operation::broadcast,
                      Operation::reduce_scatter, Operation::all_gather, Operation::all_to_all,
                      Operation::scatter, Operation::gather, Operation::send_receive));
static_assert(ordinal(AIGPU_CCL_ALL_REDUCE, AIGPU_CCL_REDUCE, AIGPU_CCL_BROADCAST,
                      AIGPU_CCL_REDUCE_SCATTER, AIGPU_CCL_ALL_GATHER, AIGPU_CCL_ALL_TO_ALL,
                      AIGPU_CCL_SCATTER, AIGPU_CCL_GATHER, AIGPU_CCL_SEND_RECEIVE));
static_assert(ordinal(Algorithm::automatic, Algorithm::ring, Algorithm::double_tree,
                      Algorithm::hierarchical, Algorithm::pairwise));
static_assert(ordinal(AIGPU_CCL_AUTOMATIC, AIGPU_CCL_RING, AIGPU_CCL_DOUBLE_TREE,
                      AIGPU_CCL_HIERARCHICAL, AIGPU_CCL_PAIRWISE));
static_assert(ordinal(Fabric::local, Fabric::d2d, Fabric::pcie, Fabric::network));
static_assert(ordinal(AIGPU_CCL_LOCAL, AIGPU_CCL_D2D, AIGPU_CCL_PCIE, AIGPU_CCL_NETWORK));
static_assert(ordinal(Action::combine, Action::copy));
static_assert(ordinal(AIGPU_CCL_COMBINE, AIGPU_CCL_COPY));

// An independent cursor and its borrowed schedule stay alive through
// each transfer, even if the wrapper's last external handle is released.
struct Cursor final {
  Cursor(TensorPlan plan, Rank rank, Input input)
      : plan(std::move(plan))
      , participant(Participant::begin(this->plan, rank, input)) {}

  aigpuCclStep next() const;

  const TensorPlan plan;
  Participant participant;
  std::mutex mutex;
};

using Local = std::shared_ptr<Cursor>;
#ifdef AIGPU_CCL_DISTRIBUTED
using World = std::shared_ptr<const std::vector<transport::Communicator>>;
using Directory = std::shared_ptr<const transport::Metadata>;
using Workers = std::shared_ptr<transport::Job>;
using Object = std::variant<Topology, TensorPlan, Local, World, Directory, Workers,
                            transport::Communicator, transport::Program>;
#else
using Object = std::variant<Topology, TensorPlan, Local>;
#endif
struct HandleError {
  const char* message;
};

Object find(aigpuCclHandle handle);
aigpuCclHandle publish(Object object);
aigpuCclStatus record(aigpuCclStatus status, const char* message) noexcept;
aigpuCclStatus status(Code code) noexcept;

template <typename Function>
aigpuCclStatus protect(Function&& function) noexcept {
  try {
    function();
    return record(AIGPU_CCL_OK, "");
  } catch (const Error& error) {
    return record(status(error.code()), error.what());
  } catch (const HandleError& error) {
    return record(AIGPU_CCL_INVALID_HANDLE, error.message);
  } catch (const std::bad_alloc&) {
    return record(AIGPU_CCL_NO_MEMORY, "host allocation failed");
  } catch (const std::length_error& error) {
    return record(AIGPU_CCL_RESOURCE_LIMIT, error.what());
  } catch (const std::exception& error) {
    return record(AIGPU_CCL_INTERNAL_ERROR, error.what());
  } catch (...) {
    return record(AIGPU_CCL_INTERNAL_ERROR, "unknown exception in collective API");
  }
}

template <typename T>
T lookup(aigpuCclHandle handle) {
  const auto object = find(handle);
  auto* value = std::get_if<T>(&object);
  if (!value) {
    throw HandleError{"incorrect collective handle type"};
  }
  return *value;
}

template <typename T>
void array(T* data, std::size_t count) {
  detail::end_address(data, detail::multiply(sizeof(T), count));
  require(!count || reinterpret_cast<std::uintptr_t>(data) % alignof(T) == 0,
          Code::invalid_argument, "misaligned collective argument");
}

template <typename T>
T& required(T* object) {
  array(object, 1);
  return *object;
}

template <typename T>
T checked(std::uint32_t value, T maximum) {
  require(value <= static_cast<std::uint32_t>(maximum), Code::invalid_argument,
          "unsupported collective enumeration value");
  return static_cast<T>(value);
}

template <typename T>
const T& at(const std::vector<T>& list, std::size_t index) {
  require(index < list.size(), Code::invalid_argument, "collective record index out of range");
  return list[index];
}

template <typename T>
std::vector<T> sequence(const T* data, std::size_t count, std::size_t limit) {
  require(count <= limit, Code::resource_limit, "collective array exceeds its limit");
  array(data, count);
  if (count) {
    return {data, data + count};
  }
  return {};
}

template <typename T>
void disjoint(T* object, const void* data, std::size_t bytes) {
  const auto end = detail::end_address(data, bytes);
  if (object && bytes) {
    const auto first = reinterpret_cast<std::uintptr_t>(data);
    const auto record = reinterpret_cast<std::uintptr_t>(object);
    require(end <= record || record + sizeof(T) <= first, Code::invalid_argument,
            "collective statistics overlap a payload");
  }
}

template <typename Function>
aigpuCclStatus with_plan(aigpuCclPlan handle, Function function) {
  return protect([&] {
    const auto plan = lookup<TensorPlan>(handle);
    function(plan.plan());
  });
}

template <typename Function>
aigpuCclStatus with_cursor(aigpuCclParticipant handle, Function function) {
  return protect([&] {
    const auto object = lookup<Local>(handle);
    std::lock_guard<std::mutex> lock(object->mutex);
    function(*object);
  });
}

} // namespace aigpu::ccl::capi
