// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <ATen/core/Generator.h>
#include <ATen/core/Tensor.h>
#include <c10/core/Allocator.h>
#include <c10/core/Stream.h>

#include <cstdint>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

namespace aigpu::framework {

using c10::Device;
using c10::DeviceIndex;
using c10::Stream;
using at::Tensor;
using Snapshot = std::unordered_map<std::string, int64_t>;

constexpr auto kType = c10::DeviceType::PrivateUse1;
constexpr auto kKey = c10::DispatchKey::PrivateUse1;
constexpr size_t kMaxDevices = 8;

DeviceIndex count() noexcept;
DeviceIndex current() noexcept;
DeviceIndex index(int64_t requested);
Device resolve(std::optional<Device> requested);
DeviceIndex select(int64_t ordinal);
void install_limits(size_t devices, size_t bytes);
c10::Allocator* allocator();
Device owner(void* ptr);
void resize_storage(const c10::Storage& storage, size_t bytes);
void set_limit(int64_t ordinal, int64_t bytes);
std::vector<int64_t> memory_stats(int64_t ordinal);
void reset_peak(int64_t ordinal);
void validate_storage(const Tensor& tensor);

const at::Generator& default_generator(DeviceIndex ordinal);
at::Generator new_generator(DeviceIndex ordinal);

Stream current_stream(DeviceIndex ordinal);
Stream new_stream(DeviceIndex ordinal, int priority);
Stream exchange_stream(Stream stream);
void validate_stream(Stream stream);

void record(const std::string& name, DeviceIndex ordinal, int64_t items = 1);
std::vector<std::string> counter_names(int64_t ordinal);
int64_t counter(int64_t ordinal, const std::string& name);
void reset_counters(int64_t ordinal);

Tensor host_view(const Tensor& tensor);
Tensor fresh(const Tensor& like, at::IntArrayRef sizes, std::optional<at::ScalarType> type = {});
Tensor& copy_data(Tensor& to, const Tensor& from, bool non_blocking);

} // namespace aigpu::framework
