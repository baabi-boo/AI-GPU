// SPDX-License-Identifier: Apache-2.0
#include "health_fixture.h"

struct registers {
  __u32 descriptor[14];
  __u32 words[20];
  __u32 stamp;
  __u32 replace;
  __u32 reads;
  __u32 fail;
  int status;
};

static int read32(void *argument, __u32 offset, __u32 *word) {
  struct registers *memory = argument;

  CHECK(offset % 4 == 0 && offset >= AG_SENSOR_BASE && offset < AG_SENSOR_END);
  ++memory->reads;
  if (memory->fail == memory->reads) {
    return memory->status;
  }
  if (offset == AG_SENSOR_STAMP) {
    *word = memory->stamp;
    memory->stamp = memory->replace;
  } else if (offset >= AG_SENSOR_FRAME) {
    *word = memory->words[(offset - AG_SENSOR_FRAME) / 4];
  } else {
    CHECK(offset - AG_SENSOR_BASE < sizeof(memory->descriptor));
    *word = memory->descriptor[(offset - AG_SENSOR_BASE) / 4];
  }
  return 0;
}

static struct registers image(void) {
  struct registers memory = {
    .descriptor = {0x31484741U, 1, 255, 1, 80000, 96000, 3000, 500000000, 10000000},
    .words = {1, 0, 0x50515253, 0x11223344, 255, 12123, 0xfffff000U, 77000, 65678,
              320000000, 1133, 912, 1750000, 1, 3, 7, 14, 0xdeadcafe, 0xbadfefe1, 0x600ff030},
    .stamp = 2,
    .replace = 2,
  };
  return memory;
}

static void protocol(void) {
  struct registers memory = image();
  struct ag_sensor_reader reader = {&memory, read32};
  struct drm_aigpu_limits expected = thermal_limits();
  struct drm_aigpu_limits limits;
  struct drm_aigpu_sample frame;
  struct drm_aigpu_resources available = resources();
  unsigned int i;

  CHECK(!ag_read_limits(&reader, &limits));
  CHECK(!memcmp(&limits, &expected, sizeof(limits)) && memory.reads == 14);
  memory.reads = 0;
  CHECK(!ag_read_sample(&reader, &frame));
  CHECK(memory.reads == 22 && !ag_validate_sample(&limits, &available, &frame));
  CHECK(frame.sequence == 1 && frame.timestamp_ns == 0x1122334450515253ULL);
  CHECK(frame.valid == limits.sensors);
  CHECK(frame.temperature_mc[0] == 12123 && frame.temperature_mc[1] == -4096);
  CHECK(frame.temperature_mc[2] == 77000 && frame.temperature_mc[3] == 65678);
  CHECK(frame.power_uw == 320000000 && frame.vcore_mv == 912);
  CHECK(frame.fan_rpm == 1133 && frame.clock_khz == 1750000);
  CHECK(frame.ecc == DRM_AIGPU_ECC_CORRECTED && frame.unit == DRM_AIGPU_UNIT_CHANNEL);
  CHECK(frame.index == 7 && frame.count == 14 && frame.syndrome == 0xdeadcafe);
  CHECK(frame.row == 0x600ff030badfefe1ULL);
  memory.words[1] = 0x505;
  CHECK(!ag_read_sample(&reader, &frame));
  CHECK(frame.sequence == 0x50500000001ULL);

  for (i = 1; i <= 22; ++i) {
    memory = image();
    memory.fail = i;
    memory.status = i % 2 ? -EIO : 99;
    CHECK(ag_read_sample(&reader, &frame) == (i % 2 ? -EIO : -EPROTO));
    CHECK(frame.sequence == 0x50500000001ULL && memory.reads == i);
    if (i <= 14) {
      memory.reads = 0;
      CHECK(ag_read_limits(&reader, &limits) == (i % 2 ? -EIO : -EPROTO));
      CHECK(memory.reads == i && !memcmp(&limits, &expected, sizeof(limits)));
    }
  }
  memory = image();
  memory.descriptor[0] = 0;
  CHECK(ag_read_limits(&reader, &limits) == -EOPNOTSUPP && memory.reads == 1);
  memory = image();
  memory.descriptor[1]++;
  CHECK(ag_read_limits(&reader, &limits) == -EPROTONOSUPPORT);
  for (i = 9; i < 14; ++i) {
    memory = image();
    memory.descriptor[i] = 1;
    CHECK(ag_read_limits(&reader, &limits) == -EINVAL);
  }
  memory = image();
  memory.stamp = 0;
  CHECK(ag_read_sample(&reader, &frame) == -ENODATA);
  memory.stamp = 1;
  CHECK(ag_read_sample(&reader, &frame) == -EAGAIN);
  memory.replace = 4;
  CHECK(ag_read_sample(&reader, &frame) == -EAGAIN);
  CHECK(frame.sequence == 0x50500000001ULL);
  CHECK(ag_read_sample(NULL, &frame) == -EINVAL);
  CHECK(ag_read_limits(&reader, NULL) == -EINVAL);
}

static void bounds(void) {
  struct drm_aigpu_limits limits = thermal_limits();
  struct drm_aigpu_limits disabled = {0};
  struct drm_aigpu_sample good = normal(1);
  struct drm_aigpu_sample sample;
  struct drm_aigpu_resources available = resources();
  unsigned int i;

  CHECK(ag_validate_limits(&disabled) == -EINVAL);
  disabled.features = DRM_AIGPU_HEALTH_ECC;
  CHECK(!ag_validate_limits(&disabled));
  CHECK(ag_validate_sample(&disabled, NULL, &good) == -EINVAL);
  disabled.hysteresis_mc = 1;
  CHECK(ag_validate_limits(&disabled) == -EINVAL);
  disabled = limits;
  disabled.sensors &= ~DRM_AIGPU_SENSOR_POWER;
  CHECK(ag_validate_limits(&disabled) == -EINVAL);
  disabled.power_limit_uw = disabled.power_hysteresis_uw = 0;
  CHECK(!ag_validate_limits(&disabled));
  disabled.critical_mc = disabled.warm_mc;
  CHECK(ag_validate_limits(&disabled) == -ERANGE);
  disabled = limits;
  disabled.hysteresis_mc = 16001;
  CHECK(ag_validate_limits(&disabled) == -ERANGE);
  disabled = limits;
  disabled.power_hysteresis_uw = 0;
  CHECK(ag_validate_limits(&disabled) == -ERANGE);
  disabled = limits;
  disabled.power_limit_uw++;
  disabled.power_hysteresis_uw = disabled.power_limit_uw + 1;
  CHECK(ag_validate_limits(&disabled) == -ERANGE);
  for (i = 0; i < 32; ++i) {
    sample = good;
    sample.valid ^= 1U << i;
    CHECK(ag_validate_sample(&limits, NULL, &sample) == -EINVAL);
    sample = good;
    sample.ecc = 1U << i;
    CHECK(ag_validate_sample(&limits, NULL, &sample) == -EINVAL);
  }
  for (i = 0; i < 64; ++i) {
    sample = ecc(1, DRM_AIGPU_ECC_UNCORRECTABLE, DRM_AIGPU_UNIT_CLUSTER, i);
    CHECK(!ag_validate_sample(&limits, NULL, &sample));
    CHECK(ag_validate_sample(&limits, &available, &sample)
          == (available.clusters & (1ULL << i) ? 0 : -ERANGE));
  }
  sample.index = 64;
  CHECK(ag_validate_sample(&limits, NULL, &sample) == -EINVAL);
  sample = good;
  sample.temperature_mc[0] = -40001;
  CHECK(ag_validate_sample(&limits, NULL, &sample) == -ERANGE);
  sample.temperature_mc[0] = 150001;
  CHECK(ag_validate_sample(&limits, NULL, &sample) == -ERANGE);
  sample.temperature_mc[0] = -40000;
  sample.power_uw = 2000000000;
  CHECK(!ag_validate_sample(&limits, NULL, &sample));
  ++sample.power_uw;
  CHECK(ag_validate_sample(&limits, NULL, &sample) == -ERANGE);
  sample = good;
  sample.row = 1;
  CHECK(ag_validate_sample(&limits, NULL, &sample) == -EINVAL);
}

static void capture(void) {
  struct registers memory = image();
  struct ag_sensor_reader reader = {&memory, read32};
  struct station station = start_station();
  struct drm_aigpu_health status, initial;
  struct drm_aigpu_sample next;
  __s64 value = 17;

  initial = health(station);
  CHECK(!initial.last.ticket && initial.source_status == -ENODATA);
  memory.stamp = 0;
  CHECK(ag_mock_health_capture(station.device, &reader) == -ENODATA);
  CHECK(health(station).generation == initial.generation);
  CHECK(!ag_mock_health_capture(station.device, &reader));
  initial = health(station);
  CHECK(initial.corrected == 14 && initial.last.ticket == 1 && !initial.source_status);
  CHECK(!ag_sensor_value(&initial, DRM_AIGPU_SENSOR_DIE1, AG_READING_INPUT, &value));
  CHECK(value == -4096);
  CHECK(!ag_mock_health_capture(station.device, &reader));
  CHECK(health(station).corrected == 14);
  memory.replace = 4;
  CHECK(ag_mock_health_capture(station.device, &reader) == -EAGAIN);
  CHECK(health(station).generation == initial.generation);
  memory.words[16]++;
  CHECK(ag_mock_health_capture(station.device, &reader) == -ESTALE);
  status = health(station);
  CHECK(status.source_status == -ESTALE && status.read_errors == 1);
  CHECK(status.corrected == 14 && status.last.ticket == 1);
  CHECK(status.quarantined.global == DRM_AIGPU_QUARANTINE_SOURCE);
  CHECK(ag_sensor_value(&status, DRM_AIGPU_SENSOR_DIE1, AG_READING_INPUT, &value) == -ESTALE);
  CHECK(value == -4096);
  CHECK(ag_recover(&station.api, &status, &status.quarantined, NULL) == -EAGAIN);
  next = normal(2);
  next.timestamp_ns = initial.last.sample.timestamp_ns + 1;
  status = collect(station, next);
  CHECK(!status.source_status && status.generation == initial.generation + 2);
  CHECK(!ag_recover(&station.api, &status, &status.quarantined, NULL));
  CHECK(health(station).recoveries == 1);
  finish_station(station);
}

int main(void) {
  protocol();
  bounds();
  capture();
  return pass("sensor register snapshots, ranges and torn frames");
}
