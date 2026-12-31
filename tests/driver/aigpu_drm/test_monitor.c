// SPDX-License-Identifier: Apache-2.0
#include "health_fixture.h"

static struct ag_monitor start(struct station station, __u64 limit) {
  struct ag_monitor monitor;

  CHECK(!ag_monitor_start(&monitor, &station.limits, limit));
  return monitor;
}

static __u32 consume(struct ag_monitor *monitor, struct station station, __u32 budget) {
  __u32 completed;

  CHECK(!ag_monitor_pull(monitor, &station.api, budget, &completed));
  CHECK(completed <= budget);
  return completed;
}

static void measured(void) {
  struct station station = start_station();
  struct ag_monitor monitor = start(station, 100000000);
  const struct ag_summary *result = &monitor.summary;
  struct drm_aigpu_sample sample;
  __u32 average, completed;

  CHECK(ag_monitor_pull(&monitor, &station.api, 0, &completed) == -EINVAL);
  CHECK(ag_monitor_pull(&monitor, &station.api, DRM_AIGPU_HEALTH_DEPTH + 1, &completed) == -EINVAL);
  CHECK(!consume(&monitor, station, 1));
  CHECK(ag_monitor_average_power(&monitor, &average) == -ENODATA);
  sample = ecc(1, DRM_AIGPU_ECC_CORRECTED, DRM_AIGPU_UNIT_CHANNEL, 5);
  sample.power_uw = 500000000;
  sample.temperature_mc[0] = 100000;
  collect(station, sample);
  CHECK(consume(&monitor, station, 5) == 1);
  CHECK(ag_monitor_average_power(&monitor, &average) == -ENODATA);
  sample = ecc(2, DRM_AIGPU_ECC_SCRUBBED, DRM_AIGPU_UNIT_CACHE, 0);
  sample.power_uw = 400000000;
  sample.temperature_mc[0] = 88000;
  collect(station, sample);
  sample = ecc(3, DRM_AIGPU_ECC_UNCORRECTABLE, DRM_AIGPU_UNIT_CLUSTER, 0);
  sample.power_uw = 300000000;
  sample.temperature_mc[0] = -1543;
  collect(station, sample);
  sample = ecc(4, DRM_AIGPU_ECC_POISON, DRM_AIGPU_UNIT_CLUSTER, 0);
  sample.valid &= ~DRM_AIGPU_SENSOR_POWER;
  sample.power_uw = 0;
  collect(station, sample);
  collect(station, normal(5));
  CHECK(consume(&monitor, station, 2) == 2);
  CHECK(result->reports == 3 && result->first_ns == 100000000 && result->last_ns == 300000000);
  CHECK(result->energy_uj == 80000000 && !result->energy_saturated && !result->energy_remainder);
  CHECK(result->readings[0].alarm_ns == 200000000 && result->readings[0].critical_ns == 100000000);
  CHECK(result->readings[0].minimum == -1543 && result->readings[0].maximum == 100000);
  CHECK(result->readings[4].alarm_ns == 100000000);
  CHECK(result->readings[4].minimum == 300000000 && result->readings[4].maximum == 500000000);
  CHECK(!ag_monitor_average_power(&monitor, &average) && average == 400000000);
  CHECK(consume(&monitor, station, 5) == 2);
  CHECK(result->readings[4].samples == 4 && result->readings[4].covered_ns == 200000000);
  CHECK(result->readings[0].samples == 5 && result->readings[0].covered_ns == 400000000);
  CHECK(result->readings[5].samples == 5 && result->readings[5].covered_ns == 400000000);
  CHECK(result->corrected == 10 && result->scrubbed == 10
        && result->uncorrectable == 10 && result->poisoned == 10);
  sample = normal(6);
  ++sample.timestamp_ns;
  collect(station, sample);
  CHECK(consume(&monitor, station, 1) == 1);
  CHECK(result->energy_uj == 80000000 && result->readings[0].covered_ns == 400000000);
  collect(station, normal(7));
  CHECK(consume(&monitor, station, 1) == 1);
  CHECK(result->energy_uj == 120999999 && result->energy_remainder == 1180000000);
  CHECK(result->readings[0].covered_ns == 499999999);
  sample = normal(12);
  sample.timestamp_ns = 700000001;
  collect(station, sample);
  CHECK(consume(&monitor, station, 1) == 1);
  CHECK(result->reports == 8 && !result->skipped && result->missing == 4);
  CHECK(result->energy_uj == 120999999 && result->readings[0].covered_ns == 499999999);
  finish_station(station);
}

static void overwritten(void) {
  struct station station = start_station();
  struct ag_monitor monitor = start(station, 0);
  const struct ag_summary *result = &monitor.summary;
  __u64 i;

  collect(station, normal(1));
  CHECK(consume(&monitor, station, 1) == 1);
  for (i = 8; i <= 48; ++i) {
    collect(station, ecc(i, DRM_AIGPU_ECC_CORRECTED, DRM_AIGPU_UNIT_CLUSTER, 2));
  }
  CHECK(consume(&monitor, station, 32) == 32);
  CHECK(result->reports == 33 && result->skipped == 9 && result->missing == 6);
  CHECK(result->first_ns == 100000000 && result->last_ns == 4800000000ULL);
  CHECK(result->corrected == 320 && health(station).corrected == 410);
  CHECK(result->energy_uj == 1271000000 && result->readings[4].covered_ns == 3100000000ULL);
  CHECK(result->readings[0].samples == 33 && result->readings[0].covered_ns == 3100000000ULL);
  CHECK(!consume(&monitor, station, 1));
  finish_station(station);
}

static __u64 random_bits(__u64 *seed) {
  *seed ^= *seed >> 7;
  *seed ^= *seed << 16;
  *seed ^= *seed >> 11;
  return *seed;
}

// Independent wide integer integral covering sub-microjoule fractions
// as well as products too large for a single 64-bit multiply.
static void integral(void) {
  struct station station = start_station();
  struct ag_monitor monitor = start(station, 0);
  const struct ag_summary *result = &monitor.summary;
  struct drm_aigpu_sample previous = normal(1);
  __u64 seed = 0x64e78b2d66103dfULL;
  __uint128_t energy = 0;
  __u64 elapsed = 0;
  __u32 average;
  __u32 i;

  previous.timestamp_ns = 0;
  collect(station, previous);
  CHECK(consume(&monitor, station, 1) == 1);
  for (i = 2; i <= 4096; ++i) {
    struct drm_aigpu_sample sample = normal(i);
    __u64 interval = 1 + (random_bits(&seed) % (i % 3 ? 10001ULL : 1000000000000000ULL));

    elapsed += interval;
    sample.timestamp_ns = elapsed;
    sample.power_uw = random_bits(&seed) % 2000000001ULL;
    CHECK(!ag_mock_health_publish(station.device, &sample));
    CHECK(consume(&monitor, station, 1) == 1);
    energy += (__uint128_t)interval * (previous.power_uw + sample.power_uw);
    CHECK(!result->energy_saturated && result->readings[4].covered_ns == elapsed);
    CHECK(result->energy_uj == energy / 2000000000ULL);
    CHECK(result->energy_remainder == energy % 2000000000ULL);
    CHECK(!ag_monitor_average_power(&monitor, &average));
    CHECK(average == energy / (2 * elapsed));
    previous = sample;
  }
  CHECK(result->reports == 4096 && !result->skipped && !result->missing);
  finish_station(station);
}

static void overflow(void) {
  struct station station = start_station();
  struct ag_monitor monitor = start(station, 0);
  const struct ag_summary *result = &monitor.summary;
  struct drm_aigpu_sample sample = normal(1);
  __u32 average = 1;

  sample.timestamp_ns = 0;
  sample.power_uw = 2000000000;
  collect(station, sample);
  sample.sequence = 2;
  sample.timestamp_ns = UINT64_MAX / 2;
  collect(station, sample);
  CHECK(consume(&monitor, station, 2) == 2);
  CHECK(!result->energy_saturated && result->energy_uj == UINT64_MAX - 1);
  CHECK(!ag_monitor_average_power(&monitor, &average) && average == 2000000000);
  ++sample.sequence;
  ++sample.timestamp_ns;
  collect(station, sample);
  ++sample.sequence;
  ++sample.timestamp_ns;
  sample.power_uw = 23;
  collect(station, sample);
  ++sample.sequence;
  sample.timestamp_ns = UINT64_MAX;
  collect(station, sample);
  CHECK(consume(&monitor, station, 4) == 3);
  CHECK(result->energy_saturated && result->energy_uj == UINT64_MAX && !result->energy_remainder);
  CHECK(result->readings[4].covered_ns == UINT64_MAX);
  CHECK(ag_monitor_average_power(&monitor, &average) == -EOVERFLOW);
  finish_station(station);
}

static int fail_third(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct drm_aigpu_health_log *entry = payload;

  CHECK(command == DRM_IOCTL_AIGPU_HEALTH_LOG);
  if (entry->cursor == 2) {
    return -EIO;
  }
  return ag_mock_ioctl(opaque, command, payload, bytes);
}

static void progress(void) {
  struct station station = start_station();
  struct ag_monitor monitor = start(station, 0);
  struct ag_endpoint interrupted = {station.admin, fail_third};
  struct ag_monitor before;
  struct drm_aigpu_health_log entry, modified;
  __u32 completed = 0;

  collect(station, normal(1));
  collect(station, normal(2));
  collect(station, normal(3));
  CHECK(ag_monitor_pull(&monitor, &interrupted, 10, &completed) == -EIO);
  CHECK(completed == 2 && monitor.previous.ticket == 2 && monitor.summary.reports == 2);
  CHECK(!ag_health_next(&station.api, &station.limits, 2, &entry));
  before = monitor;
  modified = entry;
  modified.record.sample.timestamp_ns = before.previous.sample.timestamp_ns;
  CHECK(ag_monitor_accept(&monitor, &modified) == -EPROTO);
  modified = entry;
  ++modified.record.sample.sequence;
  CHECK(ag_monitor_accept(&monitor, &modified) == -EPROTO);
  modified = entry;
  ++modified.record.warm;
  CHECK(ag_monitor_accept(&monitor, &modified) == -EPROTO);
  modified = entry;
  ++modified.record.sample.valid;
  CHECK(ag_monitor_accept(&monitor, &modified) == -EPROTO);
  modified = entry;
  --modified.record.generation;
  CHECK(ag_monitor_accept(&monitor, &modified) == -EPROTO);
  CHECK(!memcmp(&monitor, &before, sizeof(before)));
  CHECK(!ag_monitor_accept(&monitor, &entry));
  CHECK(ag_monitor_accept(&monitor, &entry) == -ESTALE);
  CHECK(!consume(&monitor, station, 32));
  CHECK(monitor.summary.reports == 3 && monitor.summary.energy_uj == 82000000);
  finish_station(station);
}

static void damaged_hysteresis(void) {
  struct station station = start_station();
  struct ag_monitor monitor = start(station, 0);
  struct ag_monitor before;
  struct drm_aigpu_sample sample = normal(1);
  struct drm_aigpu_health_log entry, damaged;

  sample.temperature_mc[0] = 80000;
  sample.temperature_mc[1] = 96000;
  sample.power_uw = 500000000;
  collect(station, sample);
  CHECK(consume(&monitor, station, 1) == 1);
  before = monitor;
  sample = normal(2);
  sample.temperature_mc[0] = 79000;
  sample.temperature_mc[1] = 95000;
  sample.power_uw = 499000000;
  collect(station, sample);
  CHECK(!ag_health_next(&station.api, &station.limits, 1, &entry));
  damaged = entry;
  damaged.record.warm &= ~DRM_AIGPU_SENSOR_DIE0;
  CHECK(ag_monitor_accept(&monitor, &damaged) == -EPROTO);
  damaged = entry;
  damaged.record.critical = 0;
  CHECK(ag_monitor_accept(&monitor, &damaged) == -EPROTO);
  damaged = entry;
  damaged.record.power_alarm = 0;
  CHECK(ag_monitor_accept(&monitor, &damaged) == -EPROTO);
  CHECK(!memcmp(&monitor, &before, sizeof(before)));
  CHECK(!ag_monitor_accept(&monitor, &entry));
  finish_station(station);
}

int main(void) {
  measured();
  overwritten();
  integral();
  overflow();
  progress();
  damaged_hysteresis();
  return pass("telemetry accounting, exact integral and gaps");
}
