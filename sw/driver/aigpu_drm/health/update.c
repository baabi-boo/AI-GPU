// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

int ag_health_enable(struct ag_device *device, const struct drm_aigpu_limits *limits) {
  struct drm_aigpu_health *status = &device->health.status;
  int rc;

  if (device->removed) {
    return -ENODEV;
  }
  if (ag_has_health(device) || device->file_count) {
    return -EBUSY;
  }
  rc = ag_validate_limits(limits);
  if (rc) {
    return rc;
  }
  status->limits = *limits;
  status->generation = 1;
  status->source_status = -ENODATA;
  device->capabilities |= DRM_AIGPU_CAP_HEALTH;
  return 0;
}

void ag_health_notify(struct ag_device *device, __u32 event) {
  struct ag_file *file;

  for (file = device->files; file; file = file->next) {
    if (file->admin) {
      ag_post(file, event, 0, 0, device->health.status.generation);
    }
  }
}

__u32 ag_isolate(struct ag_device *device) {
  __u32 affected = 0;
  __u32 i;

  for (i = 0; i < device->slice_count; ++i) {
    struct ag_slice *slice = &device->slices[i];

    if (!ag_restricted(device, &slice->spec.resources)) {
      continue;
    }
    affected |= 1U << i;
    if (slice->state != DRM_AIGPU_SLICE_FAULTED) {
      slice->state = DRM_AIGPU_SLICE_FAULTED;
      ag_invalidate_contexts(device, i);
      ag_slice_event(device, DRM_AIGPU_EVENT_QUARANTINE, i, device->health.status.generation);
    }
  }
  return affected;
}

static bool ag_alarm(__s64 value, __s64 limit, __u32 hysteresis, bool active) {
  if (value >= limit) {
    return true;
  }
  return active && value > limit - hysteresis;
}

static __u32 ag_temperature_mask(const struct drm_aigpu_sample *sample, __u32 previous,
                                 __s32 limit, __u32 hysteresis) {
  __u32 result = previous;
  __u32 i;

  // A missing measurement cannot clear a previously observed alarm.
  for (i = 0; i < DRM_AIGPU_THERMOMETERS; ++i) {
    __u32 bit = 1U << i;

    if (!(sample->valid & bit)) {
      continue;
    }
    if (ag_alarm(sample->temperature_mc[i], limit, hysteresis, (previous & bit) != 0)) {
      result |= bit;
    } else {
      result &= ~bit;
    }
  }
  return result;
}

static void ag_compute_alarms(const struct drm_aigpu_limits *limits,
                              const struct drm_aigpu_observation *last,
                              struct drm_aigpu_observation *record) {
  const struct drm_aigpu_sample *sample = &record->sample;

  record->warm = ag_temperature_mask(sample, last->warm, limits->warm_mc, limits->hysteresis_mc);
  record->critical = ag_temperature_mask(sample, last->critical, limits->critical_mc,
                                         limits->hysteresis_mc);
  record->power_alarm = last->power_alarm;
  if (sample->valid & DRM_AIGPU_SENSOR_POWER) {
    record->power_alarm = ag_alarm(sample->power_uw, limits->power_limit_uw,
                                  limits->power_hysteresis_uw, last->power_alarm != 0);
  }
}

int ag_alarms_match(const struct drm_aigpu_limits *limits,
                    const struct drm_aigpu_observation *previous,
                    const struct drm_aigpu_observation *record) {
  struct drm_aigpu_observation expected = { .sample = record->sample };

  ag_compute_alarms(limits, previous, &expected);
  return record->warm == expected.warm && record->critical == expected.critical
      && record->power_alarm == expected.power_alarm;
}

static bool ag_update_alarms(struct drm_aigpu_health *status,
                             struct drm_aigpu_observation *record) {
  const struct drm_aigpu_observation *last = &status->last;

  ag_compute_alarms(&status->limits, last, record);
  if (record->critical) {
    status->quarantined.global |= DRM_AIGPU_QUARANTINE_THERMAL;
  }
  return record->warm != last->warm || record->critical != last->critical
      || record->power_alarm != last->power_alarm;
}

static void ag_increment(__u64 *count, __u32 delta) {
  if (*count > AG_MAX_U64 - delta) {
    *count = AG_MAX_U64;
  } else {
    *count += delta;
  }
}

static void ag_update_ecc(struct drm_aigpu_health *status, const struct drm_aigpu_sample *sample) {
  __u64 bit;

  switch (sample->ecc) {
  case DRM_AIGPU_ECC_CORRECTED:
    ag_increment(&status->corrected, sample->count);
    return;
  case DRM_AIGPU_ECC_SCRUBBED:
    ag_increment(&status->scrubbed, sample->count);
    return;
  case DRM_AIGPU_ECC_UNCORRECTABLE:
    ag_increment(&status->uncorrectable, sample->count);
    break;
  case DRM_AIGPU_ECC_POISON:
    ag_increment(&status->poisoned, sample->count);
    break;
  default:
    return;
  }
  bit = 1ULL << sample->index;
  switch (sample->unit) {
  case DRM_AIGPU_UNIT_CLUSTER:
    status->quarantined.clusters |= bit;
    break;
  case DRM_AIGPU_UNIT_CACHE:
    status->quarantined.cache_banks |= bit;
    break;
  case DRM_AIGPU_UNIT_CHANNEL:
    status->quarantined.channels |= bit;
    break;
  }
}

static int ag_new_sample(const struct ag_device *device, const struct drm_aigpu_sample *sample) {
  const struct drm_aigpu_health *status = &device->health.status;
  const struct drm_aigpu_sample *last = &status->last.sample;
  int rc = ag_validate_sample(&status->limits, &device->inventory.available, sample);

  if (rc) {
    return rc;
  }
  if (!status->source_status && !memcmp(sample, last, sizeof(*sample))) {
    return 0;
  }
  if (sample->sequence <= last->sequence
      || (status->last.ticket && sample->timestamp_ns <= last->timestamp_ns)) {
    return -ESTALE;
  }
  if (status->generation == AG_MAX_U64) {
    return -EOVERFLOW;
  }
  return 1;
}

int ag_health_update(struct ag_device *device, const struct drm_aigpu_sample *sample) {
  struct ag_health_state *state = &device->health;
  struct drm_aigpu_health *status = &state->status;
  struct drm_aigpu_observation record = {0};
  bool notify;
  int rc;

  if (device->removed) {
    return -ENODEV;
  }
  if (!ag_has_health(device)) {
    return -EOPNOTSUPP;
  }
  rc = ag_new_sample(device, sample);
  if (rc <= 0) {
    return rc;
  }
  record.sample = *sample;
  record.ticket = status->last.ticket + 1;
  record.revision = device->revision;
  record.generation = ++status->generation;
  record.gap = sample->sequence - 1 - status->last.sample.sequence;
  if (record.gap) {
    // An unseen report may have described an uncorrectable error.
    status->quarantined.global |= DRM_AIGPU_QUARANTINE_GAP;
  }
  notify = ag_update_alarms(status, &record);
  ag_update_ecc(status, sample);
  record.quarantined = status->quarantined;
  record.affected_slices = ag_isolate(device);
  state->observations[ag_record_slot(record.ticket)] = record;
  status->last = record;
  notify |= status->source_status != 0 || sample->ecc != DRM_AIGPU_ECC_NONE || record.gap != 0;
  status->source_status = 0;
  if (notify) {
    ag_health_notify(device, DRM_AIGPU_EVENT_HEALTH);
  }
  return 0;
}

int ag_health_error(struct ag_device *device, int error) {
  struct drm_aigpu_health *status = &device->health.status;
  bool first;

  if (device->removed) {
    return -ENODEV;
  }
  if (!ag_has_health(device)) {
    return -EOPNOTSUPP;
  }
  // A writer in progress supplies no observation. Retain the previous
  // stamped value. On the next coherent read, sequence detects losses.
  if (error == -EAGAIN || (error == -ENODATA && !status->last.ticket)) {
    return error;
  }
  first = !(status->quarantined.global & DRM_AIGPU_QUARANTINE_SOURCE);
  if (status->generation == AG_MAX_U64) {
    error = -EOVERFLOW;
  } else {
    ++status->generation;
  }
  ag_increment(&status->read_errors, 1);
  status->source_status = error < 0 ? error : -EPROTO;
  status->quarantined.global |= DRM_AIGPU_QUARANTINE_SOURCE;
  ag_isolate(device);
  if (first) {
    ag_health_notify(device, DRM_AIGPU_EVENT_HEALTH);
  }
  return status->source_status;
}
