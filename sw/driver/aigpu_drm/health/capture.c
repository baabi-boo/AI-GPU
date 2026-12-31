// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "../common/internal.h"
#include <aigpu/sensor.h>

static int ag_read_word(const struct ag_sensor_reader *reader, __u32 offset, __u32 *result) {
  int rc = reader->read32(reader->opaque, offset, result);

  return rc > 0 ? -EPROTO : rc;
}

static int ag_read_block(const struct ag_sensor_reader *reader, __u32 start,
                         __u32 *words, __u32 count) {
  __u32 i;

  for (i = 0; i < count; ++i) {
    int rc = ag_read_word(reader, start + 4U * i, &words[i]);

    if (rc) {
      return rc;
    }
  }
  return 0;
}

static __s32 ag_signed(__u32 bits) {
  if (bits & (1U << 31)) {
    return -1 - (__s32)~bits;
  }
  return (__s32)bits;
}

static __u64 ag_pair(const __u32 *words) {
  return words[0] | ((__u64)words[1] << 32);
}

int ag_read_limits(const struct ag_sensor_reader *reader, struct drm_aigpu_limits *out) {
  struct drm_aigpu_limits limits = {0};
  __u32 words[14];
  int rc;

  if (!reader || !reader->read32 || !out) {
    return -EINVAL;
  }
  rc = ag_read_word(reader, AG_SENSOR_BASE, &words[0]);
  if (rc) {
    return rc;
  }
  if (words[0] != AG_SENSOR_MAGIC) {
    return -EOPNOTSUPP;
  }
  rc = ag_read_block(reader, AG_SENSOR_BASE + 4, words + 1, 13);
  if (rc) {
    return rc;
  }
  if (words[1] != AG_SENSOR_VERSION) {
    return -EPROTONOSUPPORT;
  }
  if (words[9] || words[10] || words[11] || words[12] || words[13]) {
    return -EINVAL;
  }
  limits.sensors = words[2];
  limits.features = words[3];
  limits.warm_mc = ag_signed(words[4]);
  limits.critical_mc = ag_signed(words[5]);
  limits.hysteresis_mc = words[6];
  limits.power_limit_uw = words[7];
  limits.power_hysteresis_uw = words[8];
  rc = ag_validate_limits(&limits);
  if (!rc) {
    *out = limits;
  }
  return rc;
}

static void ag_decode_sample(const __u32 *words, struct drm_aigpu_sample *sample) {
  __u32 i;

  sample->sequence = ag_pair(words);
  sample->timestamp_ns = ag_pair(words + 2);
  sample->valid = words[4];
  for (i = 0; i < DRM_AIGPU_THERMOMETERS; ++i) {
    sample->temperature_mc[i] = ag_signed(words[5 + i]);
  }
  sample->power_uw = words[9];
  sample->fan_rpm = words[10];
  sample->vcore_mv = words[11];
  sample->clock_khz = words[12];
  sample->ecc = words[13];
  sample->unit = words[14];
  sample->index = words[15];
  sample->count = words[16];
  sample->syndrome = words[17];
  sample->row = ag_pair(words + 18);
}

int ag_read_sample(const struct ag_sensor_reader *reader, struct drm_aigpu_sample *out) {
  __u32 words[20];
  __u32 before, after;
  int rc;

  if (!reader || !reader->read32 || !out) {
    return -EINVAL;
  }
  rc = ag_read_word(reader, AG_SENSOR_STAMP, &before);
  if (rc) {
    return rc;
  }
  if (!before) {
    return -ENODATA;
  }
  if (before & 1U) {
    return -EAGAIN;
  }
  rc = ag_read_block(reader, AG_SENSOR_FRAME, words, 20);
  if (rc) {
    return rc;
  }
  rc = ag_read_word(reader, AG_SENSOR_STAMP, &after);
  if (rc) {
    return rc;
  }
  if (before != after) {
    return -EAGAIN;
  }
  ag_decode_sample(words, out);
  return 0;
}
