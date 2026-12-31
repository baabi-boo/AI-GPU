// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

int ag_attestation_check(const struct ag_device *device) {
  const struct ag_attester *provider = device->attester;

  if (!(device->capabilities & DRM_AIGPU_CAP_MOCK_ATTEST)) {
    return provider ? -EUCLEAN : 0;
  }
  if (!(device->capabilities & DRM_AIGPU_CAP_MOCK) || !provider || !provider->sign
      || !provider->measure || !provider->destroy || ag_identity_valid(&provider->identity)) {
    return -EUCLEAN;
  }
  return 0;
}

static int ag_available(const struct ag_device *device) {
  if (!(device->capabilities & DRM_AIGPU_CAP_MOCK)
      || !(device->capabilities & DRM_AIGPU_CAP_MOCK_ATTEST)) {
    return -EOPNOTSUPP;
  }
  return ag_attestation_check(device);
}

int ag_attestation_info(struct ag_file *file, struct drm_aigpu_attest_info *request) {
  struct ag_device *device = file->device;
  int rc = ag_available(device);

  if (rc) {
    return rc;
  }
  if (request->reserved[0] || request->reserved[1]) {
    return -EINVAL;
  }
  request->identity = device->attester->identity;
  request->issued = device->attester->issued;
  return 0;
}

static int ag_bind_object(const struct ag_attester *provider, struct ag_space *space,
                          const struct drm_aigpu_subject *subject, struct ag_measurement *measurement) {
  const struct ag_object *object;

  if (!space) {
    return -ENOENT;
  }
  object = ag_object_find(space, subject->handle);
  if (!object) {
    return -ENOENT;
  }
  if (object->version != subject->version) {
    return -ESTALE;
  }
  if (object->writable || object->access != DRM_AIGPU_ACCESS_READ) {
    return -EACCES;
  }
  measurement->handle = object->handle;
  measurement->version = object->version;
  measurement->bytes = object->bytes;
  measurement->domain = object->domain;
  measurement->role = subject->role;
  return provider->measure(object, measurement->digest);
}

/* Use the same file-private handle namespace and lock as the transfer
 * path. The measurements and reservation therefore share one snapshot. */
static int ag_snapshot_claims(struct ag_file *file, const struct drm_aigpu_challenge *challenge,
                              struct ag_claims *claims) {
  const struct ag_device *device = file->device;
  const struct ag_attester *provider = device->attester;
  const struct ag_context *context = ag_find_context(file, challenge->context);
  const struct ag_slice *slice;
  __u32 i;

  if (!context) {
    return -ENOENT;
  }
  if (challenge->revision != device->revision) {
    return -ESTALE;
  }
  if (context->state != DRM_AIGPU_CONTEXT_READY) {
    return -EIO;
  }
  slice = &device->slices[context->slice];
  if (slice->state != DRM_AIGPU_SLICE_ACTIVE) {
    return -EBUSY;
  }
  if (provider->issued == AG_MAX_U64) {
    return -EOVERFLOW;
  }

  claims->identity = provider->identity;
  claims->sequence = provider->issued + 1;
  claims->context = context->handle;
  claims->revision = device->revision;
  claims->slice = context->slice;
  claims->uid = file->uid;
  claims->owner_uid = slice->spec.owner_uid;
  claims->administrator = file->admin;
  claims->contexts = slice->contexts;
  claims->count = challenge->count;
  claims->resets = slice->resets;
  claims->capabilities = device->capabilities;
  claims->resources = slice->spec.resources;
  claims->reservation = context->reservation;
  memcpy(claims->nonce, challenge->nonce, sizeof(claims->nonce));
  memcpy(claims->report_data, challenge->report_data, sizeof(claims->report_data));
  for (i = 0; i < challenge->count; ++i) {
    int rc = ag_bind_object(provider, context->space, &challenge->objects[i], &claims->objects[i]);

    if (rc) {
      return rc;
    }
  }
  return 0;
}

int ag_attestation_quote(struct ag_file *file, struct drm_aigpu_attest *request) {
  struct ag_device *device = file->device;
  struct drm_aigpu_evidence evidence = {0};
  struct ag_claims claims = {0};
  int rc = ag_available(device);

  if (!rc) {
    rc = ag_challenge_valid(&request->challenge);
  }
  if (!rc) {
    rc = ag_snapshot_claims(file, &request->challenge, &claims);
  }
  if (!rc) {
    rc = ag_encode_claims(&claims, evidence.payload);
  }
  if (!rc) {
    rc = device->attester->sign(device->attester, &evidence);
  }
  if (!rc) {
    request->evidence = evidence;
    device->attester->issued = claims.sequence;
  }
  return rc;
}
