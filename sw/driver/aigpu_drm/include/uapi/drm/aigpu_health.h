/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_HEALTH_H
#define AIGPU_DRM_HEALTH_H

#include <uapi/drm/aigpu_drm.h>

#define DRM_AIGPU_CAP_HEALTH (1ULL << 8)
#define DRM_AIGPU_HEALTH_DEPTH 32U
#define DRM_AIGPU_THERMOMETERS 4U

#define DRM_AIGPU_SENSOR_DIE0 (1U << 0)
#define DRM_AIGPU_SENSOR_DIE1 (1U << 1)
#define DRM_AIGPU_SENSOR_HBM0 (1U << 2)
#define DRM_AIGPU_SENSOR_HBM1 (1U << 3)
#define DRM_AIGPU_SENSOR_POWER (1U << 4)
#define DRM_AIGPU_SENSOR_FAN (1U << 5)
#define DRM_AIGPU_SENSOR_VCORE (1U << 6)
#define DRM_AIGPU_SENSOR_CLOCK (1U << 7)
#define DRM_AIGPU_SENSOR_TEMPERATURE 0x0fU
#define DRM_AIGPU_SENSOR_ALL 0xffU
#define DRM_AIGPU_HEALTH_ECC (1U << 0)

#define DRM_AIGPU_ECC_NONE 0U
#define DRM_AIGPU_ECC_CORRECTED 1U
#define DRM_AIGPU_ECC_UNCORRECTABLE 2U
#define DRM_AIGPU_ECC_SCRUBBED 3U
#define DRM_AIGPU_ECC_POISON 4U

#define DRM_AIGPU_UNIT_CLUSTER 1U
#define DRM_AIGPU_UNIT_CACHE 2U
#define DRM_AIGPU_UNIT_CHANNEL 3U

#define DRM_AIGPU_QUARANTINE_THERMAL (1U << 0)
#define DRM_AIGPU_QUARANTINE_GAP (1U << 1)
#define DRM_AIGPU_QUARANTINE_SOURCE (1U << 2)
#define DRM_AIGPU_QUARANTINE_ALL 7U

#define DRM_AIGPU_EVENT_HEALTH 18U
#define DRM_AIGPU_EVENT_QUARANTINE 19U
#define DRM_AIGPU_EVENT_RECOVERY 20U

/* Static source capabilities. Temperatures are in millidegrees Celsius.
 * Hysteresis is a positive delta from an alarm's rising threshold. */
struct drm_aigpu_limits {
  __u32 sensors;
  __u32 features;
  __s32 warm_mc;
  __s32 critical_mc;
  __u32 hysteresis_mc;
  __u32 power_limit_uw;
  __u32 power_hysteresis_uw;
  __u32 reserved;
};

/* A missing input has a clear valid bit and a zero payload. The ECC
 * record is a delta for this single report. The row is a source-local
 * diagnostic index, never a pointer or a host physical address. */
struct drm_aigpu_sample {
  __aligned_u64 sequence;
  __aligned_u64 timestamp_ns;
  __u32 valid;
  __s32 temperature_mc[DRM_AIGPU_THERMOMETERS];
  __u32 power_uw;
  __u32 fan_rpm;
  __u32 vcore_mv;
  __u32 clock_khz;
  __u32 ecc;
  __u32 unit;
  __u32 index;
  __u32 count;
  __u32 syndrome;
  __aligned_u64 row;
};

struct drm_aigpu_quarantine {
  __aligned_u64 clusters;
  __aligned_u64 cache_banks;
  __aligned_u64 channels;
  __u32 global;
  __u32 reserved;
};

/* An immutable observation. Ticket counts accepted reports, sequence
 * counts emitted reports and gap counts missing reports since the
 * previous ticket. The first emitted sequence is one. */
struct drm_aigpu_observation {
  struct drm_aigpu_sample sample;
  struct drm_aigpu_quarantine quarantined;
  __aligned_u64 revision;
  __aligned_u64 generation;
  __aligned_u64 ticket;
  __aligned_u64 gap;
  __u32 warm;
  __u32 critical;
  __u32 power_alarm;
  __u32 affected_slices;
};

/* Administrator read. The current layout, generation and quarantine
 * can change after last without rewriting any historical observation.
 * The absence of an initial sample is indicated by last.ticket == 0. */
struct drm_aigpu_health {
  struct drm_aigpu_header header;
  struct drm_aigpu_limits limits;
  struct drm_aigpu_observation last;
  struct drm_aigpu_quarantine quarantined;
  __aligned_u64 revision;
  __aligned_u64 generation;
  __aligned_u64 corrected;
  __aligned_u64 uncorrectable;
  __aligned_u64 scrubbed;
  __aligned_u64 poisoned;
  __aligned_u64 recoveries;
  __aligned_u64 read_errors;
  __s32 source_status;
  __u32 reserved;
};

/* Administrator read of the first retained report after cursor. */
struct drm_aigpu_health_log {
  struct drm_aigpu_header header;
  __aligned_u64 cursor;
  /* output */
  __aligned_u64 latest;
  __aligned_u64 skipped;
  struct drm_aigpu_observation record;
};

/* Administrative acknowledgement of a specific set of latches. Compare
 * both the layout revision and the current health generation. Returns
 * the new generation. No slice is automatically resumed. */
struct drm_aigpu_recover {
  struct drm_aigpu_header header;
  __aligned_u64 revision;
  __aligned_u64 generation;
  struct drm_aigpu_quarantine clear;
};

#define DRM_AIGPU_HEALTH 0x11
#define DRM_AIGPU_HEALTH_LOG 0x12
#define DRM_AIGPU_RECOVER 0x13

#define DRM_IOCTL_AIGPU_HEALTH \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_HEALTH, struct drm_aigpu_health)
#define DRM_IOCTL_AIGPU_HEALTH_LOG \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_HEALTH_LOG, struct drm_aigpu_health_log)
#define DRM_IOCTL_AIGPU_RECOVER \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_RECOVER, struct drm_aigpu_recover)

#endif
