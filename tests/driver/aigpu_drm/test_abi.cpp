// SPDX-License-Identifier: Apache-2.0
#include <aigpu/control.h>
#include <aigpu/memory.h>
#include <aigpu/vfio.h>
#include <aigpu/queue.h>
#include <aigpu/health.h>
#include <aigpu/tier.h>
#include <aigpu/service.h>
#include <aigpu/checkpoint.h>

#include <cassert>
#include <cstddef>
#include <cstdio>
#include <type_traits>

static_assert(sizeof(drm_aigpu_header) == 16);
static_assert(sizeof(drm_aigpu_link) == 16);
static_assert(sizeof(drm_aigpu_resources) == 48);
static_assert(sizeof(drm_aigpu_slice_spec) == 56);
static_assert(sizeof(drm_aigpu_reservation) == 24);
static_assert(sizeof(drm_aigpu_query) == 112);
static_assert(sizeof(drm_aigpu_layout) == 480);
static_assert(sizeof(drm_aigpu_slice) == 128);
static_assert(sizeof(drm_aigpu_context) == 72);
static_assert(sizeof(drm_aigpu_event) == 88);
static_assert(offsetof(drm_aigpu_query, available) == 48);
static_assert(offsetof(drm_aigpu_layout, slices) == 32);
static_assert(offsetof(drm_aigpu_slice, used) == 88);
static_assert(offsetof(drm_aigpu_context, reservation) == 40);
static_assert(offsetof(drm_aigpu_event, sequence) == 48);

template <typename Request, unsigned int Command, unsigned int Number>
constexpr bool layout() {
  static_assert(std::is_standard_layout_v<Request>);
  static_assert(std::is_trivially_copyable_v<Request>);
  static_assert(alignof(Request) == 8);
  static_assert(offsetof(Request, header) == 0);
  return _IOC_SIZE(Command) == sizeof(Request)
      && _IOC_TYPE(Command) == 'd' && _IOC_DIR(Command) == (_IOC_READ | _IOC_WRITE)
      && _IOC_NR(Command) == DRM_COMMAND_BASE + Number;
}

static_assert(layout<drm_aigpu_query, DRM_IOCTL_AIGPU_QUERY, 0>());
static_assert(layout<drm_aigpu_layout, DRM_IOCTL_AIGPU_LAYOUT, 1>());
static_assert(layout<drm_aigpu_slice, DRM_IOCTL_AIGPU_SLICE, 2>());
static_assert(layout<drm_aigpu_context, DRM_IOCTL_AIGPU_CONTEXT, 3>());
static_assert(layout<drm_aigpu_event, DRM_IOCTL_AIGPU_EVENT, 4>());
static_assert(layout<drm_aigpu_memory, DRM_IOCTL_AIGPU_MEMORY, 5>());
static_assert(layout<drm_aigpu_bo, DRM_IOCTL_AIGPU_BO, 6>());
static_assert(layout<drm_aigpu_bind, DRM_IOCTL_AIGPU_BIND, 7>());
static_assert(layout<drm_aigpu_translation, DRM_IOCTL_AIGPU_TRANSLATE, 8>());
static_assert(layout<drm_aigpu_transfer, DRM_IOCTL_AIGPU_TRANSFER, 9>());
static_assert(layout<drm_aigpu_residency, DRM_IOCTL_AIGPU_RESIDENCY, 10>());
static_assert(layout<drm_aigpu_fault, DRM_IOCTL_AIGPU_FAULT, 11>());

static_assert(layout<drm_aigpu_queue, DRM_IOCTL_AIGPU_QUEUE, 12>());
static_assert(layout<drm_aigpu_submit, DRM_IOCTL_AIGPU_SUBMIT, 13>());
static_assert(layout<drm_aigpu_doorbell, DRM_IOCTL_AIGPU_DOORBELL, 14>());
static_assert(layout<drm_aigpu_inspect, DRM_IOCTL_AIGPU_INSPECT, 15>());
static_assert(layout<drm_aigpu_step, DRM_IOCTL_AIGPU_STEP, 16>());

static_assert(layout<drm_aigpu_health, DRM_IOCTL_AIGPU_HEALTH, 17>());
static_assert(layout<drm_aigpu_health_log, DRM_IOCTL_AIGPU_HEALTH_LOG, 18>());
static_assert(layout<drm_aigpu_recover, DRM_IOCTL_AIGPU_RECOVER, 19>());

static_assert(layout<drm_aigpu_cache, DRM_IOCTL_AIGPU_CACHE, 22>());
static_assert(layout<drm_aigpu_tier, DRM_IOCTL_AIGPU_TIER, 23>());
static_assert(layout<drm_aigpu_trim, DRM_IOCTL_AIGPU_TRIM, 24>());
static_assert(sizeof(drm_aigpu_cache) == 128);
static_assert(sizeof(drm_aigpu_tier) == 1632);
static_assert(sizeof(drm_aigpu_trim) == 1864);
static_assert(offsetof(drm_aigpu_tier, pages) == 96);
static_assert(offsetof(drm_aigpu_trim, victims) == 72);

static_assert(layout<drm_aigpu_service, DRM_IOCTL_AIGPU_SERVICE, 25>());
static_assert(sizeof(drm_aigpu_service) == 3744);
static_assert(offsetof(drm_aigpu_service, demand) == 160);
static_assert(offsetof(drm_aigpu_service, victims) == 1952);

static_assert(layout<drm_aigpu_page_image, DRM_IOCTL_AIGPU_PAGE_IMAGE, 26>());
static_assert(sizeof(drm_aigpu_block) == 4120);
static_assert(sizeof(drm_aigpu_page_image) == 4216);
static_assert(offsetof(drm_aigpu_page_image, block) == 96);

int main() {
  drm_aigpu_limits sensors{};
  sensors.sensors = DRM_AIGPU_SENSOR_FAN;
  assert(!ag_validate_limits(&sensors));
  drm_aigpu_resources limits{3, 5, 7, 9, 12288, 4096};
  ag_pci_image image{};
  assert(!ag_mock_image(&limits, &image));
  ag_mock_device* device;
  assert(!ag_mock_probe(&image, 1, &device));
  ag_mock_file* file;
  assert(!ag_mock_open(device, 0, 0, &file));
  ag_endpoint endpoint;
  assert(!ag_mock_endpoint(file, &endpoint));
  ag_placement placement{0, 8, 4096, 0, 1, AG_ANY_SLICE};
  drm_aigpu_context context{};
  assert(!ag_acquire(&endpoint, &placement, &context));
  assert(context.reservation.queues == 8);
  drm_aigpu_queue queue{};
  assert(!ag_queue_new(&endpoint, context.handle, 3, 4, &queue));
  ag_batch batch{};
  assert(!ag_batch_fence(&batch, DRM_AIGPU_FENCE_GPU));
  ag_submission submit{context.handle, queue.queue, 1, 0, 0, 1};
  ag_ticket ticket{};
  assert(!ag_submit_batch(&endpoint, &submit, &batch, &ticket));
  assert(!ag_drive(&endpoint, &ticket, 1, nullptr));
  drm_aigpu_cache cache{};
  assert(!ag_cache_info(&endpoint, context.handle, &cache));
  assert(cache.encoded_limit && !cache.saved_bytes && !cache.stamp);
  assert(!ag_release(&endpoint, context.handle));
  assert(!ag_mock_close(file));
  assert(!ag_mock_destroy(device));
  std::puts("aigpu_drm C++17 ABI and placement client: PASS");
}
