// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

static bool ag_valid_mask(const struct drm_aigpu_quarantine *mask,
                          const struct drm_aigpu_resources *inventory) {
  if (mask->reserved || (mask->global & ~DRM_AIGPU_QUARANTINE_ALL)) {
    return false;
  }
  if (inventory && ((mask->clusters & ~inventory->clusters)
                    || (mask->cache_banks & ~inventory->cache_banks)
                    || (mask->channels & ~inventory->channels))) {
    return false;
  }
  return true;
}

static bool ag_valid_alarm(__s64 value, __s64 threshold, __u32 delta, bool active) {
  return active ? value > threshold - delta : value < threshold;
}

static bool ag_valid_alarms(const struct drm_aigpu_limits *limits,
                            const struct drm_aigpu_observation *record) {
  const struct drm_aigpu_sample *sample = &record->sample;
  __u32 sensors = limits->sensors & DRM_AIGPU_SENSOR_TEMPERATURE;
  __u32 i;

  if ((record->warm & ~sensors) || (record->critical & ~record->warm)
      || (record->critical && !(record->quarantined.global & DRM_AIGPU_QUARANTINE_THERMAL))
      || record->power_alarm > 1
      || (record->power_alarm && !(limits->sensors & DRM_AIGPU_SENSOR_POWER))) {
    return false;
  }
  for (i = 0; i < DRM_AIGPU_THERMOMETERS; ++i) {
    __u32 bit = 1U << i;
    __s32 heat = sample->temperature_mc[i];

    if ((sample->valid & bit)
        && (!ag_valid_alarm(heat, limits->warm_mc, limits->hysteresis_mc, record->warm & bit)
            || !ag_valid_alarm(heat, limits->critical_mc, limits->hysteresis_mc,
                               record->critical & bit))) {
      return false;
    }
  }
  return !(sample->valid & DRM_AIGPU_SENSOR_POWER)
      || ag_valid_alarm(sample->power_uw, limits->power_limit_uw, limits->power_hysteresis_uw,
                        record->power_alarm);
}

static bool ag_valid_containment(const struct drm_aigpu_observation *record) {
  const struct drm_aigpu_sample *sample = &record->sample;
  const struct drm_aigpu_quarantine *mask = &record->quarantined;
  __u64 bit;

  if (record->gap && !(mask->global & DRM_AIGPU_QUARANTINE_GAP)) {
    return false;
  }
  if (sample->ecc != DRM_AIGPU_ECC_UNCORRECTABLE && sample->ecc != DRM_AIGPU_ECC_POISON) {
    return true;
  }
  bit = 1ULL << sample->index;
  switch (sample->unit) {
  case DRM_AIGPU_UNIT_CLUSTER:
    return mask->clusters & bit;
  case DRM_AIGPU_UNIT_CACHE:
    return mask->cache_banks & bit;
  case DRM_AIGPU_UNIT_CHANNEL:
    return mask->channels & bit;
  default:
    return false;
  }
}

int ag_validate_observation(const struct drm_aigpu_limits *limits,
                            const struct drm_aigpu_resources *inventory,
                            const struct drm_aigpu_observation *record) {
  if (!record || ag_validate_sample(limits, inventory, &record->sample)) {
    return -EINVAL;
  }
  if (!record->ticket || !record->revision || record->generation <= record->ticket
      || record->sample.sequence < record->ticket
      || record->gap > record->sample.sequence - record->ticket
      || (record->ticket == 1 && record->gap != record->sample.sequence - 1)
      || (record->affected_slices >> DRM_AIGPU_MAX_SLICES)
      || !ag_valid_mask(&record->quarantined, inventory)
      || !ag_valid_alarms(limits, record) || !ag_valid_containment(record)) {
    return -EPROTO;
  }
  return 0;
}

static bool ag_valid_generation(const struct drm_aigpu_health *health) {
  __u64 remaining;

  if (!health->generation || health->last.ticket >= health->generation) {
    return false;
  }
  remaining = health->generation - 1 - health->last.ticket;
  if (health->recoveries > remaining) {
    return false;
  }
  remaining -= health->recoveries;
  return health->read_errors == remaining
      || (health->generation == AG_MAX_U64 && health->read_errors > remaining);
}

/* ag_valid_generation has already established the counter bounds. */
static bool ag_current_mask(const struct drm_aigpu_health *health) {
  struct drm_aigpu_quarantine expected = health->last.quarantined;

  if (health->last.generation != health->generation) {
    return true;
  }
  // Error containment can still latch SOURCE after the counter fills.
  // No recovery or new report can occur at that same generation.
  if (health->generation == AG_MAX_U64
      && health->read_errors > AG_MAX_U64 - 1 - health->last.ticket - health->recoveries) {
    if (health->source_status != -EOVERFLOW) {
      return false;
    }
    expected.global |= DRM_AIGPU_QUARANTINE_SOURCE;
  }
  return !memcmp(&expected, &health->quarantined, sizeof(expected));
}

int ag_validate_health(const struct drm_aigpu_health *health,
                       const struct drm_aigpu_resources *inventory) {
  const struct drm_aigpu_observation empty = {0};
  const struct drm_aigpu_observation *last;

  if (!health || ag_validate_limits(&health->limits)) {
    return -EINVAL;
  }
  last = &health->last;
  if (health->reserved || !health->revision || !ag_valid_generation(health)
      || !ag_valid_mask(&health->quarantined, inventory) || health->source_status > 0
      || (health->read_errors && health->source_status
          && !(health->quarantined.global & DRM_AIGPU_QUARANTINE_SOURCE))) {
    return -EPROTO;
  }
  if (!last->ticket) {
    if (memcmp(last, &empty, sizeof(empty)) || !health->source_status || health->recoveries
        || health->corrected || health->uncorrectable || health->scrubbed || health->poisoned) {
      return -EPROTO;
    }
    return 0;
  }
  if (ag_validate_observation(&health->limits, inventory, last)
      || last->revision > health->revision || last->generation > health->generation
      || (health->source_status && !health->read_errors)
      || !ag_current_mask(health)) {
    return -EPROTO;
  }
  return 0;
}

static bool ag_valid_history_entry(const struct ag_device *device,
                                   const struct drm_aigpu_observation *record) {
  const struct drm_aigpu_health *status = &device->health.status;
  __u32 i;

  if (ag_validate_observation(&status->limits, &device->inventory.available, record)
      || record->revision > device->revision || record->generation > status->generation) {
    return false;
  }
  if (record->revision == device->revision) {
    __u32 affected = 0;

    for (i = 0; i < device->slice_count; ++i) {
      if (ag_quarantined(&record->quarantined, &device->slices[i].spec.resources)) {
        affected |= 1U << i;
      }
    }
    if (record->affected_slices != affected) {
      return false;
    }
  }
  return true;
}

static bool ag_ordered(const struct drm_aigpu_observation *earlier,
                       const struct drm_aigpu_observation *later) {
  return earlier->ticket < later->ticket && earlier->generation < later->generation
      && earlier->revision <= later->revision
      && earlier->sample.timestamp_ns < later->sample.timestamp_ns
      && earlier->sample.sequence < later->sample.sequence
      && later->gap == later->sample.sequence - earlier->sample.sequence - 1;
}

static int ag_recount(const struct ag_device *device) {
  const struct ag_health_state *state = &device->health;
  const struct drm_aigpu_health *status = &state->status;
  const struct drm_aigpu_observation *later = NULL;
  __u64 ticket = status->last.ticket;
  __u64 counts[DRM_AIGPU_ECC_POISON + 1] = {0};
  __u32 i;

  for (i = 0; i < DRM_AIGPU_HEALTH_DEPTH && i < ticket; ++i) {
    const struct drm_aigpu_observation *record = &state->observations[ag_record_slot(ticket - i)];

    if (record->ticket != ticket - i || !ag_valid_history_entry(device, record)) {
      return -EUCLEAN;
    }
    if (later ? !ag_ordered(record, later) : memcmp(&status->last, record, sizeof(*record))) {
      return -EUCLEAN;
    }
    if (later && !ag_alarms_match(&status->limits, record, later)) {
      return -EUCLEAN;
    }
    counts[record->sample.ecc] += record->sample.count;
    later = record;
  }
  if (counts[DRM_AIGPU_ECC_CORRECTED] > status->corrected
      || counts[DRM_AIGPU_ECC_UNCORRECTABLE] > status->uncorrectable
      || counts[DRM_AIGPU_ECC_SCRUBBED] > status->scrubbed
      || counts[DRM_AIGPU_ECC_POISON] > status->poisoned) {
    return -EUCLEAN;
  }
  if (ticket <= DRM_AIGPU_HEALTH_DEPTH
      && (counts[DRM_AIGPU_ECC_CORRECTED] != status->corrected
          || counts[DRM_AIGPU_ECC_UNCORRECTABLE] != status->uncorrectable
          || counts[DRM_AIGPU_ECC_SCRUBBED] != status->scrubbed
          || counts[DRM_AIGPU_ECC_POISON] != status->poisoned)) {
    return -EUCLEAN;
  }
  return 0;
}

int ag_health_verify(const struct ag_device *device) {
  struct drm_aigpu_health status;
  __u32 i;

  if (!ag_has_health(device)) {
    return 0;
  }
  status = device->health.status;
  status.revision = device->revision;
  if (ag_validate_health(&status, &device->inventory.available)) {
    return -EUCLEAN;
  }
  for (i = 0; i < device->slice_count; ++i) {
    const struct ag_slice *slice = &device->slices[i];

    if (ag_restricted(device, &slice->spec.resources) && slice->state != DRM_AIGPU_SLICE_FAULTED) {
      return -EUCLEAN;
    }
  }
  return ag_recount(device);
}
