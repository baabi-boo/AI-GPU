/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_TEST_FIXTURE_H
#define AIGPU_TEST_FIXTURE_H

#include <aigpu/control.h>
#include <aigpu/vfio.h>

#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned long checks;

#define CHECK(expr) do { \
  ++checks; \
  if (!(expr)) { \
    fprintf(stderr, "%s:%d: failed %s\n", __FILE__, __LINE__, #expr); \
    abort(); \
  } \
} while (0)

#define CALL(file, name, object) \
  ag_mock_ioctl((file), DRM_IOCTL_AIGPU_##name, &(object), sizeof(object))

#define INIT(value) do { \
  memset(&(value), 0, sizeof(value)); \
  (value).header.size = sizeof(value); \
  (value).header.version = DRM_AIGPU_VERSION; \
} while (0)

static inline int pass(const char *name) {
  printf("aigpu_drm %s: %lu checks PASS\n", name, checks);
  return 0;
}

static inline struct drm_aigpu_resources resources(void) {
  struct drm_aigpu_resources limits = {
    .clusters = 0x5555,
    .cache_banks = 0xff,
    .channels = 0xff,
    .queues = UINT64_MAX,
    .local_bytes = 8ULL << 30,
    .system_bytes = 4ULL << 30,
  };

  return limits;
}

static inline struct ag_mock_device *probe(void) {
  struct drm_aigpu_resources limits = resources();
  struct ag_pci_image image;
  struct ag_mock_device *device = NULL;

  CHECK(!ag_mock_image(&limits, &image));
  CHECK(!ag_mock_probe(&image, 4, &device));
  return device;
}

static inline struct ag_mock_file *client(struct ag_mock_device *device, unsigned int uid, int admin) {
  struct ag_mock_file *file = NULL;

  CHECK(!ag_mock_open(device, uid, admin, &file));
  return file;
}

static inline struct ag_endpoint bind_client(struct ag_mock_file *file) {
  struct ag_endpoint result;

  CHECK(!ag_mock_endpoint(file, &result));
  return result;
}

static inline struct drm_aigpu_layout divide(unsigned int count, __u64 revision) {
  struct drm_aigpu_layout layout;
  unsigned int i;

  INIT(layout);
  layout.count = count;
  layout.revision = revision;
  for (i = 0; i < count; ++i) {
    struct drm_aigpu_slice_spec *spec = &layout.slices[i];

    spec->owner_uid = 100 + i;
    spec->resources.channels = 1ULL << i;
    spec->resources.cache_banks = 1ULL << i;
    spec->resources.clusters = 1ULL << (i * 2);
    spec->resources.queues = 0xffULL << (i * 8);
    spec->resources.local_bytes = 1ULL << 30;
    spec->resources.system_bytes = 1ULL << 29;
  }
  return layout;
}

static inline struct drm_aigpu_context create(__u64 revision, __u32 slice, __u64 queues) {
  struct drm_aigpu_context result;

  INIT(result);
  result.revision = revision;
  result.operation = DRM_AIGPU_CONTEXT_CREATE;
  result.slice = slice;
  result.reservation.local_bytes = 4096;
  result.reservation.system_bytes = 4096;
  result.reservation.queues = queues;
  return result;
}

#endif
