// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DRM_C_FIXTURE_H
#define AIGPU_DRM_C_FIXTURE_H

#include "../capi/check.h"
#include <aigpu/drm_image.h>
#include <aigpu/memory.h>

#include <errno.h>

#define PAGE DRM_AIGPU_PAGE_BYTES
#define SYSTEM DRM_AIGPU_DOMAIN_SYSTEM
#define LOCAL DRM_AIGPU_DOMAIN_LOCAL
#define MANAGED DRM_AIGPU_DOMAIN_MANAGED
#define INVALID(expr) EXPECT(AIGPU_INVALID_ARGUMENT, expr)
#define RANGE(expr) EXPECT(AIGPU_OUT_OF_RANGE, expr)
#define BUSY(expr) EXPECT(AIGPU_BUSY, expr)

static inline aigpuDrmBoard board(const struct drm_aigpu_limits* sensors) {
  struct drm_aigpu_resources capacity = {0x55, 7, 15, UINT64_MAX, 1ULL << 30, 1ULL << 30};
  aigpuDrmBoard device;
  OK(aigpuDrmBoardCreate(&capacity, 4, sensors, &device));
  return device;
}

static inline aigpuDrmFile open_file(void) {
  aigpuDrmBoard device = board(NULL);
  aigpuDrmFile file;
  OK(aigpuDrmBoardOpen(device, 42, 0, &file));
  DROP(device);
  return file;
}

static inline struct ag_placement request(uint32_t lanes, size_t local, size_t system) {
  return (struct ag_placement){0, 0, local, system, lanes, AG_ANY_SLICE};
}

static inline aigpuDrmLease reserve_memory(uint32_t policy, size_t local, size_t system) {
  aigpuDrmFile file = open_file();
  struct ag_placement req = request(4, local, system);
  aigpuDrmLease lease;
  OK(aigpuDrmLeaseCreate(file, &req, policy, &lease));
  DROP(file);
  return lease;
}

static inline aigpuDrmLease reserve(void) {
  return reserve_memory(AIGPU_DRM_FAULT_MANUAL, 64 * PAGE, 64 * PAGE);
}

static inline aigpuDrmRegion storage(aigpuDrmLease lease, size_t bytes, uint32_t domain) {
  aigpuDrmRegion region;
  OK(aigpuDrmAllocate(lease, bytes, domain, &region));
  return region;
}

static inline aigpuDrmRegion mapped(aigpuDrmLease lease, size_t bytes, uint32_t domain) {
  aigpuDrmRegion region = storage(lease, bytes, domain);
  aigpuDrmRegion view;
  OK(aigpuDrmRegionMap(region, AIGPU_READ_WRITE, NULL, &view));
  DROP(region);
  return view;
}

static inline aigpuDrmRegion slice(aigpuDrmRegion region, size_t offset, size_t bytes) {
  aigpuDrmRegion part;
  OK(aigpuDrmRegionSlice(region, offset, bytes, &part));
  return part;
}

static inline aigpuDrmView info(aigpuDrmRegion region) {
  aigpuDrmView view;
  OK(aigpuDrmRegionInfo(region, &view));
  return view;
}

static inline void fill(aigpuDrmRegion region, uint8_t byte) {
  OK(aigpuDrmRegionFill(region, &byte, 1, 0));
}

static inline void expect_bytes(aigpuDrmRegion region, uint8_t byte) {
  size_t count = info(region).bytes;
  uint8_t* data = malloc(count);
  CHECK(data != NULL);
  OK(aigpuDrmRegionInspect(region, data, count, 0));
  for (size_t i = 0; i < count; ++i) {
    CHECK(data[i] == byte);
  }
  free(data);
}

static inline void random_bytes(void* storage, size_t count, uint32_t seed) {
  uint8_t* bytes = storage;
  for (size_t i = 0; i < count; ++i) {
    seed = seed * 1664525U + 1013904223U;
    bytes[i] = seed >> 24;
  }
}

#endif
