// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"

#include <aigpu/profile.h>
#include <aigpu/profile.hpp>

namespace aigpu::b2::capi {

aigpuTimelineStats summary(const TimelineStats& stats);

} // namespace aigpu::b2::capi
