// SPDX-License-Identifier: Apache-2.0
#include <uapi/drm/aigpu_drm.h>

/* Freestanding Linux i386 layout check, no linked 32-bit libc required. */
_Static_assert(sizeof(void *) == 4, "ILP32 compile required");
_Static_assert(_Alignof(struct drm_aigpu_resources) == 8, "mask alignment");
_Static_assert(__builtin_offsetof(struct drm_aigpu_layout, slices) == 32, "slice offset");
_Static_assert(__builtin_offsetof(struct drm_aigpu_context, handle) == 24, "context offset");
_Static_assert(__builtin_offsetof(struct drm_aigpu_event, sequence) == 48, "event offset");
_Static_assert(DRM_IOCTL_AIGPU_QUERY == 0xc0706440U, "query ABI");
_Static_assert(DRM_IOCTL_AIGPU_LAYOUT == 0xc1e06441U, "layout ABI");
_Static_assert(DRM_IOCTL_AIGPU_SLICE == 0xc0806442U, "slice ABI");
_Static_assert(DRM_IOCTL_AIGPU_CONTEXT == 0xc0486443U, "context ABI");
_Static_assert(DRM_IOCTL_AIGPU_EVENT == 0xc0586444U, "event ABI");

#include <uapi/drm/aigpu_memory.h>
_Static_assert(DRM_IOCTL_AIGPU_MEMORY == 0xc0986445U, "memory ABI");
_Static_assert(DRM_IOCTL_AIGPU_BO == 0xc0486446U, "object ABI");
_Static_assert(DRM_IOCTL_AIGPU_BIND == 0xc2a86447U, "bind ABI");
_Static_assert(DRM_IOCTL_AIGPU_TRANSLATE == 0xc0786448U, "translation ABI");
_Static_assert(DRM_IOCTL_AIGPU_TRANSFER == 0xc4586449U, "payload ABI");
_Static_assert(DRM_IOCTL_AIGPU_RESIDENCY == 0xc0c0644aU, "residency ABI");
_Static_assert(DRM_IOCTL_AIGPU_FAULT == 0xc058644bU, "fault ABI");

#include <uapi/drm/aigpu_queue.h>
_Static_assert(sizeof(struct drm_aigpu_line) == 64, "line ABI");
_Static_assert(__builtin_offsetof(struct drm_aigpu_submit, lines) == 64, "payload offset");
_Static_assert(DRM_IOCTL_AIGPU_QUEUE == 0xc090644cU, "queue ABI");
_Static_assert(DRM_IOCTL_AIGPU_SUBMIT == 0xc450644dU, "submission ABI");
_Static_assert(DRM_IOCTL_AIGPU_DOORBELL == 0xc030644eU, "doorbell ABI");
_Static_assert(DRM_IOCTL_AIGPU_INSPECT == 0xc078644fU, "inspector ABI");
_Static_assert(DRM_IOCTL_AIGPU_STEP == 0xc0706450U, "scheduler ABI");

#include <uapi/drm/aigpu_health.h>
_Static_assert(sizeof(struct drm_aigpu_limits) == 32, "limits ABI");
_Static_assert(sizeof(struct drm_aigpu_sample) == 80, "sample ABI");
_Static_assert(sizeof(struct drm_aigpu_observation) == 160, "observation ABI");
_Static_assert(DRM_IOCTL_AIGPU_HEALTH == 0xc1386451U, "health ABI");
_Static_assert(DRM_IOCTL_AIGPU_HEALTH_LOG == 0xc0c86452U, "health history ABI");
_Static_assert(DRM_IOCTL_AIGPU_RECOVER == 0xc0406453U, "recovery ABI");

#include <uapi/drm/aigpu_attest.h>
_Static_assert(sizeof(struct drm_aigpu_identity) == 96, "provider ABI");
_Static_assert(sizeof(struct drm_aigpu_challenge) == 216, "challenge ABI");
_Static_assert(sizeof(struct drm_aigpu_evidence) == 672, "evidence ABI");
_Static_assert(sizeof(struct drm_aigpu_attest_info) == 128, "discovery ABI");
_Static_assert(sizeof(struct drm_aigpu_attest) == 904, "quote ABI");
_Static_assert(DRM_IOCTL_AIGPU_ATTEST_INFO == 0xc0806454U, "discovery number");
_Static_assert(DRM_IOCTL_AIGPU_ATTEST == 0xc3886455U, "quote number");

#include <uapi/drm/aigpu_tier.h>
_Static_assert(sizeof(struct drm_aigpu_page) == 24, "managed page ABI");
_Static_assert(sizeof(struct drm_aigpu_victim) == 56, "trim record ABI");
_Static_assert(DRM_IOCTL_AIGPU_CACHE == 0xc0806456U, "cache ABI");
_Static_assert(DRM_IOCTL_AIGPU_TIER == 0xc6606457U, "managed tier ABI");
_Static_assert(DRM_IOCTL_AIGPU_TRIM == 0xc7486458U, "trim ABI");

#include <uapi/drm/aigpu_service.h>
_Static_assert(sizeof(struct drm_aigpu_demand) == 56, "managed demand ABI");
_Static_assert(DRM_IOCTL_AIGPU_SERVICE == 0xcea06459U, "service ABI");

#include <uapi/drm/aigpu_checkpoint.h>
_Static_assert(sizeof(struct drm_aigpu_block) == 4120, "page block ABI");
_Static_assert(__builtin_offsetof(struct drm_aigpu_page_image, block) == 96, "block offset");
_Static_assert(DRM_IOCTL_AIGPU_PAGE_IMAGE == 0xd078645aU, "checkpoint ABI");
