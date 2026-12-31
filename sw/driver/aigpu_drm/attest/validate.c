// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "format.h"

static bool ag_all_zero(const void *data, size_t bytes) {
  const __u8 *values = data;
  size_t i;

  for (i = 0; i < bytes; ++i) {
    if (values[i]) {
      return false;
    }
  }
  return true;
}

int ag_identity_valid(const struct drm_aigpu_identity *identity) {
  if (!identity || !identity->security_version
      || ag_all_zero(identity->instance, sizeof(identity->instance))
      || ag_all_zero(identity->public_key, sizeof(identity->public_key))) {
    return -EINVAL;
  }
  if (identity->provider != DRM_AIGPU_PROVIDER_MOCK
      || identity->signature != DRM_AIGPU_SIGN_ED25519
      || identity->digest != DRM_AIGPU_DIGEST_SHA256) {
    return -EPROTONOSUPPORT;
  }
  return 0;
}

int ag_challenge_valid(const struct drm_aigpu_challenge *challenge) {
  __u32 previous = 0;
  __u32 i;

  if (!challenge || !challenge->context || !challenge->revision || challenge->reserved
      || challenge->count > DRM_AIGPU_ATTEST_OBJECTS
      || ag_all_zero(challenge->nonce, sizeof(challenge->nonce))) {
    return -EINVAL;
  }
  for (i = 0; i < DRM_AIGPU_ATTEST_OBJECTS; ++i) {
    const struct drm_aigpu_subject *object = &challenge->objects[i];
    __u32 j;

    if (i >= challenge->count) {
      if (!ag_all_zero(object, sizeof(*object))) {
        return -EINVAL;
      }
      continue;
    }
    if (!object->handle || !object->version || object->reserved || object->role <= previous) {
      return -EINVAL;
    }
    for (j = 0; j < i; ++j) {
      if (challenge->objects[j].handle == object->handle) {
        return -EINVAL;
      }
    }
    previous = object->role;
  }
  return 0;
}

int ag_measurement_valid(const struct ag_measurement *object) {
  if (!object || !object->handle || !object->version || !object->role
      || !object->bytes || object->bytes % DRM_AIGPU_PAGE_BYTES) {
    return -EINVAL;
  }
  switch (object->domain) {
  case DRM_AIGPU_DOMAIN_LOCAL:
  case DRM_AIGPU_DOMAIN_SYSTEM:
  case DRM_AIGPU_DOMAIN_MANAGED:
    return 0;
  default:
    return -EINVAL;
  }
}

static bool ag_resources_valid(const struct ag_claims *claims) {
  const struct drm_aigpu_resources *resources = &claims->resources;
  const struct drm_aigpu_reservation *reserved = &claims->reservation;
  __u64 queues = resources->queues;
  __u32 lanes = 0;

  if (!resources->clusters || !resources->cache_banks || !resources->channels
      || !resources->local_bytes || !resources->system_bytes || !reserved->queues
      || (!reserved->local_bytes && !reserved->system_bytes)
      || (reserved->queues & ~resources->queues)
      || resources->local_bytes % DRM_AIGPU_PAGE_BYTES
      || resources->system_bytes % DRM_AIGPU_PAGE_BYTES
      || reserved->local_bytes % DRM_AIGPU_PAGE_BYTES
      || reserved->system_bytes % DRM_AIGPU_PAGE_BYTES
      || reserved->local_bytes > resources->local_bytes
      || reserved->system_bytes > resources->system_bytes) {
    return false;
  }
  while (queues) {
    ++lanes;
    queues &= queues - 1;
  }
  if (!claims->contexts || claims->contexts > lanes) {
    return false;
  }
  /* This context may hold more than one queue. Every other context
   * consumes at least one distinct queue from the same slice. */
  queues = reserved->queues;
  while (queues) {
    --lanes;
    queues &= queues - 1;
  }
  return claims->contexts - 1 <= lanes;
}

/* Objects are disjoint allocations. Account managed pages after
 * charging fixed domains since their page placement is unconstrained. */
static bool ag_covered(const struct ag_claims *claims) {
  __u64 local = claims->reservation.local_bytes;
  __u64 system = claims->reservation.system_bytes;
  __u64 managed = 0;
  __u32 i;

  for (i = 0; i < claims->count; ++i) {
    const struct ag_measurement *object = &claims->objects[i];

    switch (object->domain) {
    case DRM_AIGPU_DOMAIN_LOCAL:
      if (!(claims->capabilities & DRM_AIGPU_CAP_LOCAL_MODEL) || object->bytes > local) {
        return false;
      }
      local -= object->bytes;
      break;
    case DRM_AIGPU_DOMAIN_SYSTEM:
      if (object->bytes > system) {
        return false;
      }
      system -= object->bytes;
      break;
    case DRM_AIGPU_DOMAIN_MANAGED:
      if (!(claims->capabilities & DRM_AIGPU_CAP_MANAGED)
          || object->bytes > ~(__u64)0 - managed) {
        return false;
      }
      managed += object->bytes;
      break;
    default:
      return false;
    }
  }
  return managed <= local || managed - local <= system;
}

int ag_claims_valid(const struct ag_claims *claims) {
  const __u64 required = DRM_AIGPU_CAP_MOCK | DRM_AIGPU_CAP_MOCK_ATTEST | DRM_AIGPU_CAP_SLICES
                       | DRM_AIGPU_CAP_MEMORY | DRM_AIGPU_CAP_SOFTWARE_QUEUES;
  __u32 previous = 0;
  __u32 i;

  if (!claims || ag_identity_valid(&claims->identity) || !claims->sequence
      || !claims->context || !claims->revision || claims->slice >= DRM_AIGPU_MAX_SLICES
      || claims->uid == DRM_AIGPU_PUBLIC || claims->administrator > 1
      || (!claims->administrator && claims->owner_uid != DRM_AIGPU_PUBLIC
          && claims->owner_uid != claims->uid)
      || claims->count > DRM_AIGPU_ATTEST_OBJECTS
      || ag_all_zero(claims->nonce, sizeof(claims->nonce))
      || (claims->capabilities & required) != required || !ag_resources_valid(claims)) {
    return -EPROTO;
  }
  for (i = 0; i < DRM_AIGPU_ATTEST_OBJECTS; ++i) {
    const struct ag_measurement *object = &claims->objects[i];
    __u32 j;

    if (i >= claims->count) {
      if (!ag_all_zero(object, sizeof(*object))) {
        return -EPROTO;
      }
      continue;
    }
    if (ag_measurement_valid(object) || object->role <= previous) {
      return -EPROTO;
    }
    for (j = 0; j < i; ++j) {
      if (claims->objects[j].handle == object->handle) {
        return -EPROTO;
      }
    }
    previous = object->role;
  }
  return ag_covered(claims) ? 0 : -EPROTO;
}

int ag_claims_match(const struct ag_claims *claims, const struct drm_aigpu_challenge *challenge) {
  __u32 i;

  if (claims->count > DRM_AIGPU_ATTEST_OBJECTS || claims->count != challenge->count
      || claims->context != challenge->context || claims->revision != challenge->revision
      || memcmp(claims->nonce, challenge->nonce, sizeof(claims->nonce))
      || memcmp(claims->report_data, challenge->report_data, sizeof(claims->report_data))) {
    return -ESTALE;
  }
  for (i = 0; i < claims->count; ++i) {
    const struct ag_measurement *object = &claims->objects[i];
    const struct drm_aigpu_subject *subject = &challenge->objects[i];

    if (object->handle != subject->handle || object->role != subject->role
        || object->version != subject->version) {
      return -ESTALE;
    }
  }
  return 0;
}
