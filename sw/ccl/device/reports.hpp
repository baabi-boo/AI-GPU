// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dispatch.hpp"
#include <aigpu/ccl/device_plan.hpp>

namespace aigpu::ccl::resident::detail {

std::size_t inspect(const abi::Dispatch& job, const Bytes& bytes);
void verify(const Work& expected, const Work& actual);

} // namespace aigpu::ccl::resident::detail
