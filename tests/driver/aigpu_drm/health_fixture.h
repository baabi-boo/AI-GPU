/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_HEALTH_FIXTURE_H
#define AIGPU_HEALTH_FIXTURE_H

#include "fixture.h"
#include <aigpu/health.h>

struct station {
  struct ag_mock_device *device;
  struct ag_mock_file *admin;
  struct ag_endpoint api;
  struct drm_aigpu_limits limits;
};

static inline struct drm_aigpu_limits thermal_limits(void) {
  struct drm_aigpu_limits limits = {
    .sensors = DRM_AIGPU_SENSOR_ALL,
    .features = DRM_AIGPU_HEALTH_ECC,
    .warm_mc = 80000,
    .critical_mc = 96000,
    .hysteresis_mc = 3000,
    .power_limit_uw = 500000000,
    .power_hysteresis_uw = 10000000,
  };
  return limits;
}

static inline struct station start_station(void) {
  struct station station;

  station.device = probe();
  station.limits = thermal_limits();
  CHECK(!ag_mock_health_enable(station.device, &station.limits));
  station.admin = client(station.device, 0, 1);
  station.api = bind_client(station.admin);
  return station;
}

static inline struct drm_aigpu_health health(struct station station) {
  struct drm_aigpu_health result;
  struct drm_aigpu_resources inventory = resources();

  CHECK(!ag_health_read(&station.api, &result));
  CHECK(!ag_validate_health(&result, &inventory));
  CHECK(!ag_mock_audit(station.device));
  return result;
}

static inline struct drm_aigpu_sample normal(__u64 sequence) {
  struct drm_aigpu_sample report = {
    .sequence = sequence,
    .timestamp_ns = sequence * 100000000ULL,
    .valid = DRM_AIGPU_SENSOR_ALL,
    .temperature_mc = {63300, 67125, 55650, 57000},
    .power_uw = 410000000,
    .fan_rpm = 2140,
    .vcore_mv = 1030,
    .clock_khz = 1400000,
  };
  return report;
}

static inline struct drm_aigpu_sample ecc(__u64 sequence, __u32 kind, __u32 unit, __u32 index) {
  struct drm_aigpu_sample report = normal(sequence);

  report.ecc = kind;
  report.unit = unit;
  report.index = index;
  report.syndrome = 0x453;
  report.row = 0x688;
  report.count = 10;
  return report;
}

static inline struct drm_aigpu_health collect(struct station station, struct drm_aigpu_sample sample) {
  struct drm_aigpu_health result;

  CHECK(!ag_mock_health_publish(station.device, &sample));
  result = health(station);
  CHECK(!memcmp(&result.last.sample, &sample, sizeof(sample)));
  return result;
}

static inline void finish_station(struct station station) {
  CHECK(!ag_mock_audit(station.device));
  CHECK(!ag_mock_close(station.admin));
  CHECK(!ag_mock_destroy(station.device));
}

#endif
