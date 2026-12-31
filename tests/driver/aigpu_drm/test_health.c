// SPDX-License-Identifier: Apache-2.0
#include "health_fixture.h"

static void availability(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *admin = client(device, 0, 1);
  struct ag_endpoint api = bind_client(admin);
  struct drm_aigpu_limits limits = thermal_limits();
  struct drm_aigpu_sample sample = normal(1);
  struct drm_aigpu_health status;
  struct drm_aigpu_health_log log;
  struct drm_aigpu_recover recover;
  struct ag_snapshot snapshot;

  CHECK(!ag_snapshot_read(&api, &snapshot));
  CHECK(!(snapshot.device.capabilities & DRM_AIGPU_CAP_HEALTH));
  CHECK(ag_health_read(&api, &status) == -EOPNOTSUPP);
  CHECK(ag_health_next(&api, &limits, 0, &log) == -EOPNOTSUPP);
  CHECK(ag_mock_health_publish(device, &sample) == -EOPNOTSUPP);
  CHECK(ag_mock_health_enable(device, &limits) == -EBUSY);
  CHECK(!ag_mock_close(admin));
  limits.hysteresis_mc = 0;
  CHECK(ag_mock_health_enable(device, &limits) == -ERANGE);
  limits = thermal_limits();
  CHECK(!ag_mock_health_enable(device, &limits));
  CHECK(ag_mock_health_enable(device, &limits) == -EBUSY);
  admin = client(device, 0, 0);
  api = bind_client(admin);
  CHECK(!ag_snapshot_read(&api, &snapshot));
  CHECK(snapshot.device.capabilities & DRM_AIGPU_CAP_HEALTH);
  CHECK(ag_health_read(&api, &status) == -EPERM);
  CHECK(ag_health_next(&api, &limits, 0, &log) == -EPERM);
  INIT(recover);
  CHECK(CALL(admin, RECOVER, recover) == -EPERM);
  CHECK(!ag_mock_close(admin));
  admin = client(device, 5, 1);
  api = bind_client(admin);
  INIT(status);
  status.reserved = 1;
  CHECK(CALL(admin, HEALTH, status) == -EINVAL);
  CHECK(!ag_health_read(&api, &status));
  CHECK(status.generation == 1 && !status.last.ticket && status.source_status == -ENODATA);
  CHECK(ag_health_next(&api, &limits, 0, &log) == -EAGAIN);
  CHECK(ag_health_next(&api, &limits, 1, &log) == -EINVAL);
  CHECK(!ag_mock_close(admin));
  CHECK(!ag_mock_destroy(device));
}

static __s64 reading(const struct drm_aigpu_health *status, __u32 bit, enum ag_reading which) {
  __s64 result;

  CHECK(!ag_sensor_value(status, bit, which, &result));
  return result;
}

static void sensors(void) {
  const __s64 expected[8] = {-40000, 67125, 55650, 57000, 410000000, 2140, 1030, 1400000};
  const char *labels[8] = {"Compute die 0", "Compute die 1", "HBM stack 0", "HBM stack 1",
                           "Board input", "Board fan", "Core voltage", "Core clock"};
  struct station station = start_station();
  struct drm_aigpu_health status = health(station);
  struct drm_aigpu_sample sample = normal(1);
  __u32 i;
  __s64 value;

  CHECK(!ag_sensor_label(0) && !ag_sensor_label(3) && !ag_sensor_label(256));
  CHECK(ag_sensor_value(&status, 3, AG_READING_INPUT, &value) == -EINVAL);
  CHECK(ag_sensor_value(&status, 1, (enum ag_reading)255, &value) == -EINVAL);
  for (i = 0; i < 8; ++i) {
    __u32 bit = 1U << i;

    CHECK(!strcmp(ag_sensor_label(bit), labels[i]));
    CHECK(ag_sensor_value(&status, bit, AG_READING_INPUT, &value) == -ENODATA);
    if (i < 4) {
      CHECK(reading(&status, bit, AG_READING_MAX) == 80000);
      CHECK(reading(&status, bit, AG_READING_MAX_CLEAR) == 77000);
      CHECK(reading(&status, bit, AG_READING_CRITICAL) == 96000);
      CHECK(reading(&status, bit, AG_READING_CRITICAL_CLEAR) == 93000);
    } else {
      CHECK(ag_sensor_value(&status, bit, AG_READING_CRITICAL, &value) == -EOPNOTSUPP);
      if (i == 4) {
        CHECK(reading(&status, bit, AG_READING_MAX) == 500000000);
        CHECK(reading(&status, bit, AG_READING_MAX_CLEAR) == 490000000);
      } else {
        CHECK(ag_sensor_value(&status, bit, AG_READING_MAX, &value) == -EOPNOTSUPP);
      }
    }
  }
  sample.temperature_mc[0] = -40000;
  status = collect(station, sample);
  for (i = 0; i < 8; ++i) {
    __u32 bit = 1U << i;

    CHECK(reading(&status, bit, AG_READING_INPUT) == expected[i]);
    if (i < 5) {
      CHECK(!reading(&status, bit, AG_READING_MAX_ALARM));
    } else {
      CHECK(ag_sensor_value(&status, bit, AG_READING_MAX_ALARM, &value) == -EOPNOTSUPP);
    }
    if (i < 4) {
      CHECK(!reading(&status, bit, AG_READING_CRITICAL_ALARM));
    } else {
      CHECK(ag_sensor_value(&status, bit, AG_READING_CRITICAL_ALARM, &value) == -EOPNOTSUPP);
    }
  }
  status.limits.sensors &= ~DRM_AIGPU_SENSOR_CLOCK;
  CHECK(ag_sensor_value(&status, DRM_AIGPU_SENSOR_CLOCK, AG_READING_INPUT, &value) == -EOPNOTSUPP);
  finish_station(station);
}

static void hysteresis(void) {
  struct station station = start_station();
  struct drm_aigpu_sample sample = normal(1);
  struct drm_aigpu_health status;
  struct ag_event_batch batch;
  __s64 value;

  sample.temperature_mc[0] = 79999;
  sample.temperature_mc[1] = 80000;
  sample.temperature_mc[2] = 95999;
  sample.temperature_mc[3] = 96000;
  sample.power_uw = 500000000;
  status = collect(station, sample);
  CHECK(status.last.warm == 14 && status.last.critical == 8 && status.last.power_alarm);
  CHECK(status.quarantined.global == DRM_AIGPU_QUARANTINE_THERMAL);
  CHECK(reading(&status, 8, AG_READING_CRITICAL_ALARM) == 1);
  CHECK(reading(&status, 4, AG_READING_MAX_ALARM) == 1);
  CHECK(reading(&status, 16, AG_READING_MAX_ALARM) == 1);
  sample = normal(2);
  sample.temperature_mc[1] = 77001;
  sample.temperature_mc[2] = 77000;
  sample.temperature_mc[3] = 93001;
  sample.power_uw = 490000001;
  status = collect(station, sample);
  CHECK(status.last.warm == 10 && status.last.critical == 8 && status.last.power_alarm);
  sample = (struct drm_aigpu_sample){ .sequence = 3, .timestamp_ns = 300000000 };
  status = collect(station, sample);
  CHECK(status.last.warm == 10 && status.last.critical == 8 && status.last.power_alarm);
  CHECK(ag_sensor_value(&status, 8, AG_READING_CRITICAL_ALARM, &value) == -ENODATA);
  CHECK(ag_sensor_value(&status, 16, AG_READING_INPUT, &value) == -ENODATA);
  sample = normal(4);
  sample.temperature_mc[1] = 77000;
  sample.temperature_mc[3] = 93000;
  sample.power_uw = 490000000;
  status = collect(station, sample);
  CHECK(status.last.warm == 8 && !status.last.critical && !status.last.power_alarm);
  status = collect(station, normal(5));
  CHECK(!status.last.warm && !status.last.critical && !status.last.power_alarm);
  CHECK(status.quarantined.global == DRM_AIGPU_QUARANTINE_THERMAL);
  CHECK(!ag_events_read(&station.api, 0, &batch));
  CHECK(batch.count == 5 && !batch.skipped);
  CHECK(batch.records[0].type == DRM_AIGPU_EVENT_QUARANTINE);
  CHECK(batch.records[1].type == DRM_AIGPU_EVENT_HEALTH && batch.records[1].value == 2);
  CHECK(batch.records[2].value == 3 && batch.records[3].value == 5 && batch.records[4].value == 6);
  finish_station(station);
}

static void reject_frames(void) {
  struct station station = start_station();
  struct drm_aigpu_sample sample = normal(1);
  struct drm_aigpu_health before = collect(station, sample);
  struct drm_aigpu_health after;

  // An identical register can be observed on multiple interrupts.
  CHECK(!ag_mock_health_publish(station.device, &sample));
  ++sample.fan_rpm;
  CHECK(ag_mock_health_publish(station.device, &sample) == -ESTALE);
  ++sample.sequence;
  CHECK(ag_mock_health_publish(station.device, &sample) == -ESTALE);
  sample = ecc(2, DRM_AIGPU_ECC_POISON, DRM_AIGPU_UNIT_CLUSTER, 1);
  CHECK(ag_mock_health_publish(station.device, &sample) == -ERANGE);
  sample.index = 64;
  CHECK(ag_mock_health_publish(station.device, &sample) == -EINVAL);
  sample = normal(2);
  sample.power_uw = 2000000001;
  CHECK(ag_mock_health_publish(station.device, &sample) == -ERANGE);
  sample = normal(2);
  sample.valid &= ~DRM_AIGPU_SENSOR_POWER;
  CHECK(ag_mock_health_publish(station.device, &sample) == -EINVAL);
  after = health(station);
  CHECK(!memcmp(&before, &after, sizeof(before)));
  finish_station(station);
}

static void history(void) {
  struct station station = start_station();
  struct drm_aigpu_health_log entry;
  struct drm_aigpu_health status;
  __u64 totals[5] = {0};
  __u64 cursor = 0;
  __u32 i;

  for (i = 1; i <= 109; ++i) {
    struct drm_aigpu_sample sample = ecc(i, 1 + i % 4, DRM_AIGPU_UNIT_CHANNEL, i % 8);
    sample.count = UINT32_MAX - i;
    status = collect(station, sample);
    totals[sample.ecc] += sample.count;
    CHECK(status.last.ticket == i && status.generation == i + 1);
    CHECK(status.corrected == totals[1] && status.uncorrectable == totals[2]);
    CHECK(status.scrubbed == totals[3] && status.poisoned == totals[4]);
  }
  for (i = 78; i <= 109; ++i) {
    struct drm_aigpu_health_log copy;

    CHECK(!ag_health_next(&station.api, &station.limits, cursor, &entry));
    CHECK(!ag_health_next(&station.api, &station.limits, cursor, &copy));
    CHECK(!memcmp(&copy, &entry, sizeof(entry)));
    CHECK(entry.cursor == cursor && entry.latest == 109 && entry.skipped == (cursor ? 0 : 77));
    CHECK(entry.record.ticket == i && entry.record.sample.sequence == i);
    CHECK(entry.record.sample.count == UINT32_MAX - i && !entry.record.gap);
    cursor = entry.record.ticket;
  }
  CHECK(ag_health_next(&station.api, &station.limits, cursor, &entry) == -EAGAIN);
  CHECK(ag_health_next(&station.api, &station.limits, UINT64_MAX, &entry) == -EINVAL);
  finish_station(station);
}

static int mutate(void *opaque, unsigned int command, void *payload, size_t bytes) {
  int rc = ag_mock_ioctl(opaque, command, payload, bytes);

  CHECK(!rc);
  if (command == DRM_IOCTL_AIGPU_HEALTH) {
    struct drm_aigpu_health *status = payload;
    ++status->read_errors;
  } else if (command == DRM_IOCTL_AIGPU_HEALTH_LOG) {
    struct drm_aigpu_health_log *log = payload;
    ++log->skipped;
  } else {
    struct drm_aigpu_recover *ack = payload;
    CHECK(command == DRM_IOCTL_AIGPU_RECOVER);
    ++ack->generation;
  }
  return 0;
}

static void responses(void) {
  struct station station = start_station();
  struct ag_endpoint damaged = {station.admin, mutate};
  struct drm_aigpu_health status;
  struct drm_aigpu_health_log entry = {0};
  __u64 generation = 99;

  collect(station, ecc(1, DRM_AIGPU_ECC_POISON, DRM_AIGPU_UNIT_CHANNEL, 0));
  status = collect(station, normal(2));
  CHECK(ag_health_read(&damaged, &status) == -EPROTO);
  CHECK(!status.read_errors);
  CHECK(ag_health_next(&damaged, &station.limits, 0, &entry) == -EPROTO);
  CHECK(!entry.latest && !entry.skipped);
  CHECK(ag_recover(&damaged, &status, &status.quarantined, &generation) == -EPROTO);
  CHECK(generation == 99);
  status = health(station);
  CHECK(status.generation == 4 && status.recoveries == 1 && !status.quarantined.channels);
  finish_station(station);
}

static void saturation(void) {
  struct station station = start_station();
  struct drm_aigpu_health status = collect(station, normal(1));

  // Reach the counter boundary without iterating through 2^64 reports.
  status.last.generation = status.generation = UINT64_MAX;
  status.read_errors = UINT64_MAX - 3;
  status.recoveries = 1;
  CHECK(!ag_validate_health(&status, NULL));
  ++status.read_errors;
  status.source_status = -EOVERFLOW;
  status.quarantined.global = DRM_AIGPU_QUARANTINE_SOURCE;
  CHECK(!ag_validate_health(&status, NULL));
  status.quarantined.cache_banks = 1;
  CHECK(ag_validate_health(&status, NULL) == -EPROTO);
  status.quarantined.cache_banks = 0;
  status.quarantined.global |= DRM_AIGPU_QUARANTINE_GAP;
  CHECK(ag_validate_health(&status, NULL) == -EPROTO);
  status.quarantined.global = DRM_AIGPU_QUARANTINE_SOURCE;
  status.source_status = -EIO;
  CHECK(ag_validate_health(&status, NULL) == -EPROTO);
  status.source_status = -EOVERFLOW;
  --status.read_errors;
  CHECK(ag_validate_health(&status, NULL) == -EPROTO);
  finish_station(station);
}

int main(void) {
  availability();
  sensors();
  hysteresis();
  reject_frames();
  history();
  responses();
  saturation();
  return pass("health access, hysteresis, ECC and journal");
}
