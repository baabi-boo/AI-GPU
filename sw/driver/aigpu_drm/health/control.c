// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

static int ag_admin_health(const struct ag_file *file) {
  if (!file->admin) {
    return -EPERM;
  }
  if (!ag_has_health(file->device)) {
    return -EOPNOTSUPP;
  }
  return 0;
}

int ag_health_query(struct ag_file *file, struct drm_aigpu_health *request) {
  struct drm_aigpu_header header = request->header;
  int rc = ag_admin_health(file);

  if (rc) {
    return rc;
  }
  if (request->reserved) {
    return -EINVAL;
  }
  *request = file->device->health.status;
  request->header = header;
  request->revision = file->device->revision;
  return 0;
}

int ag_health_history(struct ag_file *file, struct drm_aigpu_health_log *request) {
  const struct ag_health_state *state = &file->device->health;
  __u64 latest = state->status.last.ticket;
  __u64 cursor = request->cursor;
  __u64 oldest;
  __u64 next;
  int rc = ag_admin_health(file);

  if (rc) {
    return rc;
  }
  if (cursor > latest) {
    return -EINVAL;
  }
  if (cursor == latest) {
    return -EAGAIN;
  }
  oldest = latest > DRM_AIGPU_HEALTH_DEPTH ? latest - DRM_AIGPU_HEALTH_DEPTH + 1 : 1;
  next = cursor + 1 < oldest ? oldest : cursor + 1;
  request->latest = latest;
  request->skipped = next - cursor - 1;
  request->record = state->observations[ag_record_slot(next)];
  return 0;
}

static bool ag_same_fault(const struct drm_aigpu_sample *sample,
                          const struct drm_aigpu_quarantine *clear) {
  __u64 mask;

  if (sample->ecc != DRM_AIGPU_ECC_POISON && sample->ecc != DRM_AIGPU_ECC_UNCORRECTABLE) {
    return false;
  }
  mask = 1ULL << sample->index;
  switch (sample->unit) {
  case DRM_AIGPU_UNIT_CLUSTER:
    return clear->clusters & mask;
  case DRM_AIGPU_UNIT_CACHE:
    return clear->cache_banks & mask;
  case DRM_AIGPU_UNIT_CHANNEL:
    return clear->channels & mask;
  default:
    return true;
  }
}

static int ag_check_ack(const struct drm_aigpu_health *status,
                        const struct drm_aigpu_quarantine *clear) {
  const struct drm_aigpu_quarantine *latched = &status->quarantined;
  const struct drm_aigpu_observation *last = &status->last;
  __u32 sensors = status->limits.sensors & DRM_AIGPU_SENSOR_TEMPERATURE;

  if (clear->reserved || (clear->global & ~DRM_AIGPU_QUARANTINE_ALL)
      || !(clear->clusters || clear->cache_banks || clear->channels || clear->global)) {
    return -EINVAL;
  }
  if ((clear->clusters & ~latched->clusters) || (clear->cache_banks & ~latched->cache_banks)
      || (clear->channels & ~latched->channels) || (clear->global & ~latched->global)) {
    return -ENOENT;
  }
  if (!last->ticket || status->source_status || last->gap || ag_same_fault(&last->sample, clear)) {
    return -EAGAIN;
  }
  if (clear->global && (last->warm || (last->sample.valid & sensors) != sensors)) {
    return -EAGAIN;
  }
  return 0;
}

int ag_health_recover(struct ag_file *file, struct drm_aigpu_recover *request) {
  struct ag_device *device = file->device;
  struct drm_aigpu_health *status = &device->health.status;
  const struct drm_aigpu_quarantine *clear = &request->clear;
  __u32 i;
  int rc = ag_admin_health(file);

  if (rc) {
    return rc;
  }
  if (request->revision != device->revision || request->generation != status->generation) {
    return -ESTALE;
  }
  if (status->generation == AG_MAX_U64) {
    return -EOVERFLOW;
  }
  rc = ag_check_ack(status, clear);
  if (rc) {
    return rc;
  }
  for (i = 0; i < device->slice_count; ++i) {
    const struct ag_slice *slice = &device->slices[i];

    if (slice->contexts && ag_quarantined(clear, &slice->spec.resources)) {
      return -EBUSY;
    }
  }
  // Recovery acknowledges an operator action. Keep slices stopped
  // until explicitly resumed, and leave every historical record intact.
  status->quarantined.clusters &= ~clear->clusters;
  status->quarantined.cache_banks &= ~clear->cache_banks;
  status->quarantined.channels &= ~clear->channels;
  status->quarantined.global &= ~clear->global;
  request->generation = ++status->generation;
  ++status->recoveries;
  ag_health_notify(device, DRM_AIGPU_EVENT_RECOVERY);
  return 0;
}
