// SPDX-License-Identifier: Apache-2.0
#include "health.h"
#include "../health/state.h"

#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

static void ag_add_count(__u64 *value, __u32 increment) {
  *value = *value > UINT64_MAX - increment ? UINT64_MAX : *value + increment;
}

static void ag_count_ecc(struct ag_summary *summary, const struct drm_aigpu_sample *sample) {
  switch (sample->ecc) {
  case DRM_AIGPU_ECC_CORRECTED:
    ag_add_count(&summary->corrected, sample->count);
    break;
  case DRM_AIGPU_ECC_UNCORRECTABLE:
    ag_add_count(&summary->uncorrectable, sample->count);
    break;
  case DRM_AIGPU_ECC_SCRUBBED:
    ag_add_count(&summary->scrubbed, sample->count);
    break;
  case DRM_AIGPU_ECC_POISON:
    ag_add_count(&summary->poisoned, sample->count);
    break;
  }
}

/* Trapezoidal integration in microwatt-nanoseconds. Split the duration
 * before multiplying so the fractional product fits in 64 bits even
 * for two 2000 W endpoints. Preserve fractional microjoules exactly. */
static bool ag_energy(__u64 ns, __u64 sum_uw, __u64 *energy, __u32 *remainder) {
  __u64 large = ns / AG_ENERGY_DENOMINATOR;
  __u64 small = ns % AG_ENERGY_DENOMINATOR;
  __u64 numerator = small * sum_uw + *remainder;
  __u64 carry = numerator / AG_ENERGY_DENOMINATOR;

  if (carry > UINT64_MAX - *energy || (large && sum_uw > (UINT64_MAX - *energy - carry) / large)) {
    return false;
  }
  *energy += large * sum_uw + carry;
  *remainder = numerator % AG_ENERGY_DENOMINATOR;
  return true;
}

static void ag_integrate(struct ag_summary *summary, const struct drm_aigpu_sample *previous,
                         const struct drm_aigpu_sample *sample, __u64 duration) {
  __u64 sum = (__u64)previous->power_uw + sample->power_uw;

  if (summary->energy_saturated) {
    return;
  }
  if (!ag_energy(duration, sum, &summary->energy_uj, &summary->energy_remainder)) {
    summary->energy_uj = UINT64_MAX;
    summary->energy_remainder = 0;
    summary->energy_saturated = 1;
  }
}

static void ag_update_metric(struct ag_metric *metric, __s64 value) {
  if (!metric->samples || value < metric->minimum) {
    metric->minimum = value;
  }
  if (!metric->samples || value > metric->maximum) {
    metric->maximum = value;
  }
  ++metric->samples;
}

static __u64 ag_duration(const struct ag_monitor *monitor,
                         const struct drm_aigpu_health_log *response) {
  const struct drm_aigpu_observation *prior = &monitor->previous;
  __u64 elapsed;

  if (!prior->ticket || response->skipped || response->record.gap) {
    return 0;
  }
  elapsed = response->record.sample.timestamp_ns - prior->sample.timestamp_ns;
  if (monitor->max_interval_ns && elapsed > monitor->max_interval_ns) {
    return 0;
  }
  return elapsed;
}

static int ag_update_metrics(struct ag_monitor *monitor, const struct drm_aigpu_health_log *response) {
  struct drm_aigpu_health status = { .limits = monitor->limits, .last = response->record };
  const struct drm_aigpu_sample *sample = &status.last.sample;
  const struct drm_aigpu_observation *prior = &monitor->previous;
  __u64 elapsed = ag_duration(monitor, response);
  __u32 i;

  for (i = 0; i < AG_METRICS; ++i) {
    __u32 sensor = 1U << i;
    struct ag_metric *metric = &monitor->summary.readings[i];
    __s64 value;

    if (!(sample->valid & sensor)) {
      continue;
    }
    if (ag_sensor_value(&status, sensor, AG_READING_INPUT, &value)) {
      return -EPROTO;
    }
    ag_update_metric(metric, value);
    if (!elapsed || !(prior->sample.valid & sensor)) {
      continue;
    }
    metric->covered_ns += elapsed;
    if (sensor == DRM_AIGPU_SENSOR_POWER) {
      ag_integrate(&monitor->summary, &prior->sample, sample, elapsed);
      if (prior->power_alarm) {
        metric->alarm_ns += elapsed;
      }
    } else if (sensor & DRM_AIGPU_SENSOR_TEMPERATURE) {
      if (prior->warm & sensor) {
        metric->alarm_ns += elapsed;
      }
      if (prior->critical & sensor) {
        metric->critical_ns += elapsed;
      }
    }
  }
  return 0;
}

static bool ag_valid_transition(const struct drm_aigpu_observation *prior,
                                const struct drm_aigpu_health_log *response) {
  const struct drm_aigpu_observation *next = &response->record;
  __u64 span;
  __u64 missed;

  if (next->generation <= prior->generation || next->revision < prior->revision
      || (prior->ticket && next->sample.timestamp_ns <= prior->sample.timestamp_ns)
      || next->sample.sequence <= prior->sample.sequence) {
    return false;
  }
  span = next->sample.sequence - prior->sample.sequence;
  if (span <= response->skipped) {
    return false;
  }
  missed = span - response->skipped - 1;
  return response->skipped ? next->gap <= missed : next->gap == missed;
}

int ag_monitor_start(struct ag_monitor *monitor, const struct drm_aigpu_limits *limits,
                     __u64 max_interval_ns) {
  struct ag_monitor initial = {0};

  if (!monitor || ag_validate_limits(limits)) {
    return -EINVAL;
  }
  initial.limits = *limits;
  initial.max_interval_ns = max_interval_ns;
  *monitor = initial;
  return 0;
}

int ag_monitor_accept(struct ag_monitor *monitor, const struct drm_aigpu_health_log *response) {
  struct ag_monitor next;
  struct ag_summary *summary = &next.summary;
  const struct drm_aigpu_observation *record;
  int rc;

  if (!monitor || !response || ag_validate_limits(&monitor->limits)) {
    return -EINVAL;
  }
  if (response->cursor != monitor->previous.ticket) {
    return -ESTALE;
  }
  record = &response->record;
  if (ag_validate_log(&monitor->limits, response)
      || !ag_valid_transition(&monitor->previous, response)
      || (!response->skipped && !ag_alarms_match(&monitor->limits, &monitor->previous, record))) {
    return -EPROTO;
  }
  next = *monitor;
  rc = ag_update_metrics(&next, response);
  if (rc) {
    return rc;
  }
  if (!summary->reports) {
    summary->first_ns = record->sample.timestamp_ns;
  }
  summary->last_ns = record->sample.timestamp_ns;
  ++summary->reports;
  summary->skipped += response->skipped;
  summary->missing = record->sample.sequence - record->ticket;
  ag_count_ecc(summary, &record->sample);
  next.previous = *record;
  *monitor = next;
  return 0;
}

int ag_monitor_pull(struct ag_monitor *monitor, const struct ag_endpoint *endpoint,
                    __u32 budget, __u32 *completed) {
  if (!monitor || !endpoint || !completed || !budget || budget > DRM_AIGPU_HEALTH_DEPTH) {
    return -EINVAL;
  }
  *completed = 0;
  while (*completed < budget) {
    struct drm_aigpu_health_log response;
    int rc = ag_health_next(endpoint, &monitor->limits, monitor->previous.ticket, &response);

    if (rc == -EAGAIN) {
      return 0;
    }
    if (rc) {
      return rc;
    }
    rc = ag_monitor_accept(monitor, &response);
    if (rc) {
      return rc;
    }
    ++*completed;
  }
  return 0;
}

int ag_monitor_average_power(const struct ag_monitor *monitor, __u32 *microwatts) {
  const struct ag_summary *summary;
  const struct ag_metric *power;
  __u64 low, high;

  if (!monitor || !microwatts || ag_validate_limits(&monitor->limits)) {
    return -EINVAL;
  }
  summary = &monitor->summary;
  power = &summary->readings[4];
  if (!power->covered_ns) {
    return -ENODATA;
  }
  if (summary->energy_saturated) {
    return -EOVERFLOW;
  }
  if (power->minimum < 0 || power->maximum < power->minimum || power->maximum > 2000000000) {
    return -EINVAL;
  }
  // Compare candidate power integrals. This avoids overflowing the
  // numerator for long captures and includes fractional microjoules.
  low = power->minimum;
  high = power->maximum;
  while (low < high) {
    __u64 middle = low + (high - low + 1) / 2;
    __u64 energy = 0;
    __u32 remainder = 0;

    if (!ag_energy(power->covered_ns, 2 * middle, &energy, &remainder)
        || energy > summary->energy_uj
        || (energy == summary->energy_uj && remainder > summary->energy_remainder)) {
      high = middle - 1;
    } else {
      low = middle;
    }
  }
  *microwatts = low;
  return 0;
}
