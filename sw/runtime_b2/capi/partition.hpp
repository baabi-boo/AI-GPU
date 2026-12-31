// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"
#include <aigpu/partition.h>
#include <aigpu/partition.hpp>

namespace aigpu::b2::capi {

using SliceGroup = std::vector<partition::Slice>;

template <> inline constexpr auto object_type<partition::Fabric> =
    aigpuObjectType(AIGPU_TYPE_FABRIC);
template <> inline constexpr auto object_type<partition::Inventory> =
    aigpuObjectType(AIGPU_TYPE_INVENTORY);
template <> inline constexpr auto object_type<partition::Proposal> =
    aigpuObjectType(AIGPU_TYPE_PROPOSAL);
template <> inline constexpr auto object_type<SliceGroup> =
    aigpuObjectType(AIGPU_TYPE_SLICE_GROUP);
template <> inline constexpr auto object_type<partition::Slice> =
    aigpuObjectType(AIGPU_TYPE_SLICE);
template <> inline constexpr auto object_type<partition::Peer> =
    aigpuObjectType(AIGPU_TYPE_PEER);
template <> inline constexpr auto object_type<partition::Incident> =
    aigpuObjectType(AIGPU_TYPE_INCIDENT);

static_assert(partition::any_device == AIGPU_ANY_DEVICE);
static_assert(partition::max_devices == AIGPU_MAX_FABRIC_DEVICES);
static_assert(partition::max_tenants == AIGPU_MAX_FABRIC_TENANTS);
static_assert(partition::max_gang == AIGPU_MAX_SLICE_GROUP);
static_assert(partition::max_search == AIGPU_MAX_SEARCH_NODES);

aigpuMasks masks(partition::Masks value);
aigpuBudget budget(const partition::Budget& value);
aigpuSliceInfo slice_info(const partition::SliceInfo& value);
aigpuAssignment placement(const partition::Assignment& value);
aigpuRouteStatus route_status(const partition::RouteStatus& value);

} // namespace aigpu::b2::capi
