/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_HEALTH_CLIENT_H
#define AIGPU_HEALTH_CLIENT_H

#include <aigpu/control.h>
#include <aigpu/sensor.h>

#ifdef __cplusplus
extern "C" {
#endif

/// Initialize an optional source before opening the mock device's
/// first file. A descriptor remains fixed for the life of the device.
int ag_mock_health_enable(struct ag_mock_device *device, const struct drm_aigpu_limits *limits);

/// Submit a normalized sample as a test producer. Malformed input
/// returns an error without changing the source or the device.
int ag_mock_health_publish(struct ag_mock_device *device, const struct drm_aigpu_sample *sample);

/// Exercise the register capture path. The reader is borrowed only
/// during the call. A corrupt published frame is a source failure and
/// can quarantine the device. Order captures from one producer.
int ag_mock_health_capture(struct ag_mock_device *device, const struct ag_sensor_reader *reader);

int ag_health_read(const struct ag_endpoint *endpoint, struct drm_aigpu_health *out);
int ag_health_next(const struct ag_endpoint *endpoint, const struct drm_aigpu_limits *limits,
                   __u64 cursor, struct drm_aigpu_health_log *out);
int ag_recover(const struct ag_endpoint *endpoint, const struct drm_aigpu_health *snapshot,
               const struct drm_aigpu_quarantine *clear, __u64 *generation);

#define AG_METRICS 8U
#define AG_ENERGY_DENOMINATOR 2000000000ULL

/* Metrics are indexed by the bit number of DRM_AIGPU_SENSOR_*.
 * Min and max are meaningful only with at least one valid measurement.
 * Alarm duration uses the state at the start of each covered interval. */
struct ag_metric {
  __u64 samples;
  __s64 minimum;
  __s64 maximum;
  __u64 covered_ns;
  __u64 alarm_ns;
  __u64 critical_ns;
};

struct ag_summary {
  __u64 reports;
  __u64 skipped;
  __u64 missing;
  __u64 first_ns;
  __u64 last_ns;
  __u64 corrected;
  __u64 uncorrectable;
  __u64 scrubbed;
  __u64 poisoned;
  __u64 energy_uj;
  __u32 energy_remainder;
  __u32 energy_saturated;
  struct ag_metric readings[AG_METRICS];
};

/* Initialize once and consume ordered records for one device. The
 * summary includes observed ECC deltas only. Source gaps and overwritten
 * reports are counted separately. */
struct ag_monitor {
  struct drm_aigpu_limits limits;
  struct drm_aigpu_observation previous;
  struct ag_summary summary;
  __u64 max_interval_ns;
};

/// A zero maximum accepts all adjacent, gap-free sample intervals.
int ag_monitor_start(struct ag_monitor *monitor, const struct drm_aigpu_limits *limits,
                     __u64 max_interval_ns);

/// Accept one response exactly at the monitor cursor. On failure the
/// monitor remains unchanged.
int ag_monitor_accept(struct ag_monitor *monitor, const struct drm_aigpu_health_log *response);

/// Consume at most budget records, with 1 <= budget <= history depth.
/// Report the successfully integrated prefix even on a later error.
int ag_monitor_pull(struct ag_monitor *monitor, const struct ag_endpoint *endpoint,
                    __u32 budget, __u32 *completed);

/// Mean power in microwatts over covered intervals. Round down and
/// return -ENODATA if no interval has two valid bounding samples.
int ag_monitor_average_power(const struct ag_monitor *monitor, __u32 *microwatts);

#ifdef __cplusplus
}
#endif
#endif
