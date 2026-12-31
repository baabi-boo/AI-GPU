// SPDX-License-Identifier: Apache-2.0
#include "crypto.h"

int ag_expectation_valid(const struct ag_expectation *expected) {
  const __u32 known = AG_ATTEST_PRIVATE_SLICE | AG_ATTEST_SOLE_CONTEXT
                    | AG_ATTEST_NONADMIN | AG_ATTEST_UNRESET;
  const struct ag_measurement absent = {0};
  __u32 i;

  if (!expected || !expected->context || !expected->revision || expected->uid == DRM_AIGPU_PUBLIC
      || expected->slice >= DRM_AIGPU_MAX_SLICES || (expected->requirements & ~known)
      || expected->count > DRM_AIGPU_ATTEST_OBJECTS
      || expected->minimum.local_bytes % DRM_AIGPU_PAGE_BYTES
      || expected->minimum.system_bytes % DRM_AIGPU_PAGE_BYTES) {
    return -EINVAL;
  }
  for (i = 0; i < DRM_AIGPU_ATTEST_OBJECTS; ++i) {
    const struct ag_measurement *object = &expected->objects[i];
    __u32 j;

    if (i >= expected->count) {
      if (memcmp(object, &absent, sizeof(absent))) {
        return -EINVAL;
      }
      continue;
    }
    if (ag_measurement_valid(object) || (i && object->role <= expected->objects[i - 1].role)) {
      return -EINVAL;
    }
    for (j = 0; j < i; ++j) {
      if (object->handle == expected->objects[j].handle) {
        return -EINVAL;
      }
    }
  }
  return 0;
}

int ag_attest_challenge(const struct ag_expectation *expected,
                        const __u8 nonce[DRM_AIGPU_NONCE_BYTES],
                        struct drm_aigpu_challenge *out) {
  struct drm_aigpu_challenge challenge = {0};
  __u32 i;

  if (!nonce || !out || ag_expectation_valid(expected)) {
    return -EINVAL;
  }
  challenge.context = expected->context;
  challenge.revision = expected->revision;
  challenge.count = expected->count;
  memcpy(challenge.nonce, nonce, sizeof(challenge.nonce));
  memcpy(challenge.report_data, expected->report_data, sizeof(challenge.report_data));
  for (i = 0; i < challenge.count; ++i) {
    challenge.objects[i].handle = expected->objects[i].handle;
    challenge.objects[i].role = expected->objects[i].role;
    challenge.objects[i].version = expected->objects[i].version;
  }
  if (ag_challenge_valid(&challenge)) {
    return -EINVAL;
  }
  *out = challenge;
  return 0;
}

// Call only after validating the authenticated challenge binding.
int ag_verify_policy(const struct ag_expectation *expected, const struct ag_claims *claims) {
  const struct drm_aigpu_reservation *minimum = &expected->minimum;
  const __u32 flags = expected->requirements;
  __u32 i;

  if (claims->uid != expected->uid || claims->slice != expected->slice
      || ((flags & AG_ATTEST_PRIVATE_SLICE) && claims->owner_uid != expected->uid)
      || ((flags & AG_ATTEST_SOLE_CONTEXT) && claims->contexts != 1)
      || ((flags & AG_ATTEST_NONADMIN) && claims->administrator)
      || ((flags & AG_ATTEST_UNRESET) && claims->resets)
      || (minimum->queues & ~claims->reservation.queues)
      || minimum->local_bytes > claims->reservation.local_bytes
      || minimum->system_bytes > claims->reservation.system_bytes) {
    return -EACCES;
  }
  for (i = 0; i < expected->count; ++i) {
    const struct ag_measurement *measured = &claims->objects[i];
    const struct ag_measurement *required = &expected->objects[i];

    if (measured->domain != required->domain || measured->bytes != required->bytes
        || memcmp(measured->digest, required->digest, sizeof(measured->digest))) {
      return -EACCES;
    }
  }
  return 0;
}
