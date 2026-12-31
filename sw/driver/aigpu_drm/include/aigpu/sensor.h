/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_SENSOR_H
#define AIGPU_SENSOR_H

#include <uapi/drm/aigpu_health.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Proposed optional BAR0 extension. Read a dword at a byte offset from
 * BAR0 and return a native integer decoded from the little-endian wire. */
#define AG_SENSOR_BASE 0x100U
#define AG_SENSOR_MAGIC 0x31484741U
#define AG_SENSOR_VERSION 1U
#define AG_SENSOR_STAMP (AG_SENSOR_BASE + 56U)
#define AG_SENSOR_FRAME (AG_SENSOR_BASE + 64U)
#define AG_SENSOR_END (AG_SENSOR_FRAME + 80U)

struct ag_sensor_reader {
  void *opaque;
  int (*read32)(void *opaque, __u32 offset, __u32 *value);
};

/// These functions read a bounded number of dwords without polling.
/// On a busy or torn frame, ag_read_sample returns -EAGAIN.
int ag_read_limits(const struct ag_sensor_reader *reader, struct drm_aigpu_limits *out);
int ag_read_sample(const struct ag_sensor_reader *reader, struct drm_aigpu_sample *out);

/// Validate a descriptor or a normalized report independently of a
/// device. With inventory supplied, also check the physical unit bit.
int ag_validate_limits(const struct drm_aigpu_limits *limits);
int ag_validate_sample(const struct drm_aigpu_limits *limits,
                       const struct drm_aigpu_resources *inventory,
                       const struct drm_aigpu_sample *sample);

int ag_validate_observation(const struct drm_aigpu_limits *limits,
                            const struct drm_aigpu_resources *inventory,
                            const struct drm_aigpu_observation *record);
int ag_validate_health(const struct drm_aigpu_health *health,
                       const struct drm_aigpu_resources *inventory);

/// A value or threshold on one sensor, in the UAPI's integer units.
/// Missing data returns -ENODATA. The caller controls sample freshness.
enum ag_reading {
  AG_READING_INPUT,
  AG_READING_MAX,
  AG_READING_MAX_CLEAR,
  AG_READING_MAX_ALARM,
  AG_READING_CRITICAL,
  AG_READING_CRITICAL_CLEAR,
  AG_READING_CRITICAL_ALARM,
};

int ag_sensor_value(const struct drm_aigpu_health *health, __u32 sensor,
                    enum ag_reading reading, __s64 *value);
const char *ag_sensor_label(__u32 sensor);

#ifdef __cplusplus
}
#endif
#endif
