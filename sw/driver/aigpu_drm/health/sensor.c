// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "../common/internal.h"
#include <aigpu/sensor.h>

#define AG_MAX_MC 150000
#define AG_MIN_MC (-40000)
#define AG_MAX_UW 2000000000U
#define AG_MAX_RPM 200000U
#define AG_MAX_MV 5000U
#define AG_MAX_KHZ 10000000U

int ag_validate_limits(const struct drm_aigpu_limits *limits) {
  if (!limits || limits->reserved || (!limits->sensors && !limits->features)
      || (limits->sensors & ~DRM_AIGPU_SENSOR_ALL) || (limits->features & ~DRM_AIGPU_HEALTH_ECC)) {
    return -EINVAL;
  }
  if (limits->sensors & DRM_AIGPU_SENSOR_TEMPERATURE) {
    if (limits->warm_mc < 10000 || limits->critical_mc <= limits->warm_mc
        || limits->critical_mc > AG_MAX_MC || !limits->hysteresis_mc
        || limits->hysteresis_mc > (__u32)limits->warm_mc
        || limits->hysteresis_mc > (__u32)(limits->critical_mc - limits->warm_mc)) {
      return -ERANGE;
    }
  } else if (limits->warm_mc || limits->critical_mc || limits->hysteresis_mc) {
    return -EINVAL;
  }
  if (limits->sensors & DRM_AIGPU_SENSOR_POWER) {
    if (!limits->power_limit_uw || limits->power_limit_uw > AG_MAX_UW
        || !limits->power_hysteresis_uw || limits->power_hysteresis_uw > limits->power_limit_uw) {
      return -ERANGE;
    }
  } else if (limits->power_limit_uw || limits->power_hysteresis_uw) {
    return -EINVAL;
  }
  return 0;
}

static int ag_validate_ecc(const struct drm_aigpu_limits *limits,
                           const struct drm_aigpu_resources *inventory,
                           const struct drm_aigpu_sample *sample) {
  __u64 available;

  if (sample->ecc == DRM_AIGPU_ECC_NONE) {
    return sample->unit || sample->index || sample->count || sample->syndrome || sample->row
         ? -EINVAL : 0;
  }
  if (!(limits->features & DRM_AIGPU_HEALTH_ECC) || !sample->count
      || sample->ecc > DRM_AIGPU_ECC_POISON || sample->index >= 64) {
    return -EINVAL;
  }
  switch (sample->unit) {
  case DRM_AIGPU_UNIT_CLUSTER:
    available = inventory ? inventory->clusters : AG_MAX_U64;
    break;
  case DRM_AIGPU_UNIT_CACHE:
    available = inventory ? inventory->cache_banks : AG_MAX_U64;
    break;
  case DRM_AIGPU_UNIT_CHANNEL:
    available = inventory ? inventory->channels : AG_MAX_U64;
    break;
  default:
    return -EINVAL;
  }
  return (available & (1ULL << sample->index)) ? 0 : -ERANGE;
}

int ag_validate_sample(const struct drm_aigpu_limits *limits,
                       const struct drm_aigpu_resources *inventory,
                       const struct drm_aigpu_sample *sample) {
  __u32 i;
  int rc = ag_validate_limits(limits);

  if (rc) {
    return rc;
  }
  if (!sample || !sample->sequence || (sample->valid & ~limits->sensors)) {
    return -EINVAL;
  }
  for (i = 0; i < DRM_AIGPU_THERMOMETERS; ++i) {
    __s32 temperature = sample->temperature_mc[i];

    if (!(sample->valid & (1U << i)) && temperature) {
      return -EINVAL;
    }
    if (temperature < AG_MIN_MC || temperature > AG_MAX_MC) {
      return -ERANGE;
    }
  }
  if ((!(sample->valid & DRM_AIGPU_SENSOR_POWER) && sample->power_uw)
      || (!(sample->valid & DRM_AIGPU_SENSOR_FAN) && sample->fan_rpm)
      || (!(sample->valid & DRM_AIGPU_SENSOR_VCORE) && sample->vcore_mv)
      || (!(sample->valid & DRM_AIGPU_SENSOR_CLOCK) && sample->clock_khz)) {
    return -EINVAL;
  }
  if (sample->power_uw > AG_MAX_UW || sample->fan_rpm > AG_MAX_RPM
      || sample->vcore_mv > AG_MAX_MV || sample->clock_khz > AG_MAX_KHZ) {
    return -ERANGE;
  }
  return ag_validate_ecc(limits, inventory, sample);
}

const char *ag_sensor_label(__u32 sensor) {
  switch (sensor) {
  case DRM_AIGPU_SENSOR_DIE0:
    return "Compute die 0";
  case DRM_AIGPU_SENSOR_DIE1:
    return "Compute die 1";
  case DRM_AIGPU_SENSOR_HBM0:
    return "HBM stack 0";
  case DRM_AIGPU_SENSOR_HBM1:
    return "HBM stack 1";
  case DRM_AIGPU_SENSOR_POWER:
    return "Board input";
  case DRM_AIGPU_SENSOR_FAN:
    return "Board fan";
  case DRM_AIGPU_SENSOR_VCORE:
    return "Core voltage";
  case DRM_AIGPU_SENSOR_CLOCK:
    return "Core clock";
  default:
    return NULL;
  }
}

static int ag_sensor_input(const struct drm_aigpu_sample *sample, __u32 sensor, __s64 *value) {
  __u32 i;

  switch (sensor) {
  case DRM_AIGPU_SENSOR_POWER:
    *value = sample->power_uw;
    break;
  case DRM_AIGPU_SENSOR_FAN:
    *value = sample->fan_rpm;
    break;
  case DRM_AIGPU_SENSOR_VCORE:
    *value = sample->vcore_mv;
    break;
  case DRM_AIGPU_SENSOR_CLOCK:
    *value = sample->clock_khz;
    break;
  default:
    for (i = 0; i < DRM_AIGPU_THERMOMETERS; ++i) {
      if (sensor == (1U << i)) {
        *value = sample->temperature_mc[i];
        return 0;
      }
    }
    return -EOPNOTSUPP;
  }
  return 0;
}

static int ag_sensor_threshold(const struct drm_aigpu_limits *limits, __u32 sensor,
                               enum ag_reading reading, __s64 *value) {
  bool is_power = sensor == DRM_AIGPU_SENSOR_POWER;
  bool is_temperature = (sensor & DRM_AIGPU_SENSOR_TEMPERATURE) != 0;
  bool critical = reading == AG_READING_CRITICAL || reading == AG_READING_CRITICAL_CLEAR;

  if (!is_temperature && (!is_power || critical)) {
    return -EOPNOTSUPP;
  }
  if (is_power) {
    *value = limits->power_limit_uw;
    if (reading == AG_READING_MAX_CLEAR) {
      *value -= limits->power_hysteresis_uw;
    }
  } else {
    *value = critical ? limits->critical_mc : limits->warm_mc;
    if (reading == AG_READING_MAX_CLEAR || reading == AG_READING_CRITICAL_CLEAR) {
      *value -= limits->hysteresis_mc;
    }
  }
  return 0;
}

int ag_sensor_value(const struct drm_aigpu_health *health, __u32 sensor,
                    enum ag_reading reading, __s64 *value) {
  const struct drm_aigpu_observation *last;

  if (!health || !value || !ag_sensor_label(sensor)) {
    return -EINVAL;
  }
  if (!(sensor & health->limits.sensors)) {
    return -EOPNOTSUPP;
  }
  switch (reading) {
  case AG_READING_MAX:
  case AG_READING_MAX_CLEAR:
  case AG_READING_CRITICAL:
  case AG_READING_CRITICAL_CLEAR:
    return ag_sensor_threshold(&health->limits, sensor, reading, value);
  case AG_READING_INPUT:
  case AG_READING_MAX_ALARM:
  case AG_READING_CRITICAL_ALARM:
    break;
  default:
    return -EINVAL;
  }
  if (health->source_status) {
    return health->source_status < 0 ? health->source_status : -EPROTO;
  }
  last = &health->last;
  if (!last->ticket || !(last->sample.valid & sensor)) {
    return -ENODATA;
  }
  if (reading == AG_READING_INPUT) {
    return ag_sensor_input(&last->sample, sensor, value);
  }
  if (sensor == DRM_AIGPU_SENSOR_POWER && reading == AG_READING_MAX_ALARM) {
    *value = last->power_alarm;
    return 0;
  }
  if (sensor & DRM_AIGPU_SENSOR_TEMPERATURE) {
    __u32 alarms = reading == AG_READING_MAX_ALARM ? last->warm : last->critical;

    *value = (alarms & sensor) != 0;
    return 0;
  }
  return -EOPNOTSUPP;
}
