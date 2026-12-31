// SPDX-License-Identifier: Apache-2.0
#include <aigpu/memory.h>
#include "fixture.hpp"

using namespace test;

static_assert(sizeof(aigpuSpace) == sizeof(aigpuHandle));
static_assert(sizeof(ag_vm_snapshot) >= sizeof(drm_aigpu_memory));

namespace {

void invalid() {
  auto empty = MockDevice();
  REJECT(Code::invalid_handle, empty.open(101));
  REJECT(Code::invalid_handle, File().events());
  REJECT(Code::invalid_handle, Lease().info());
  REJECT(Code::invalid_argument, File::connect({}, std::make_shared<int>(42)));
  REJECT(Code::invalid_argument, device().open(DRM_AIGPU_PUBLIC));
  auto file = device().open(123, true);
  DRIVER_ERROR(-EOPNOTSUPP, Monitor{file});
  REJECT(Code::invalid_argument, file.reserve(request(), FaultPolicy(42)));
  REJECT(Code::invalid_argument, file.control(1, 0, Control(42)));
  REJECT(Code::out_of_range, file.configure(1, std::vector<drm_aigpu_slice_spec>(10)));
  auto none = resources();
  none.clusters = 0;
  REJECT(Code::invalid_argument, MockDevice::create(none, 4));
  VERIFY(!file.cleanup().errors);
  VERIFY(DriverError(INT32_MIN, nullptr).status() == -EPROTO);
  VERIFY(DriverError(42, "transfer").code() == Code::malformed_data);
  VERIFY(DriverError(-ENOSPC, "fault").code() == Code::out_of_memory);
}

std::vector<drm_aigpu_slice_spec> layout() {
  return {{{1, 1, 1, 0xff, 1ULL << 30, 1ULL << 29}, 101, 0},
          {{4, 2, 2, 0xff00, 1ULL << 30, 1ULL << 29}, 102, 0}};
}

void placement() {
  auto board = device();
  auto admin = board.open(100, true);
  auto a = board.open(101);
  auto b = board.open(102);
  auto initial = admin.snapshot();
  VERIFY(initial.visible == 1 && initial.device.layout_revision == 1);
  VERIFY(initial.device.link.active_vectors == 4);
  VERIFY(initial.device.capabilities & DRM_AIGPU_CAP_MOCK);
  DRIVER_ERROR(-EPERM, a.configure(1, {}));
  VERIFY(admin.configure(1, layout()) == 2);
  VERIFY(a.snapshot().visible == 1 && b.snapshot().visible == 2);
  VERIFY(admin.snapshot().visible == 3);
  DRIVER_ERROR(-ESTALE, admin.configure(1, {}));
  DRIVER_ERROR(-ENOSPC, a.reserve(request(9)));
  auto fixed = request(3, 4 * page, 4 * page, 0x40);
  fixed.revision = 2;
  fixed.slice = 0;
  auto lease = a.reserve(fixed);
  auto other = b.reserve(request());
  auto x = lease.info();
  VERIFY(x.handle && x.reservation.queues == 0x43 && x.slice == 0);
  VERIFY(x.revision == 2 && x.state == DRM_AIGPU_CONTEXT_READY);
  VERIFY(other.info().slice == 1 && other.info().reservation.queues == 0xf00);
  DRIVER_ERROR(-EBUSY, admin.configure(2, layout()));
  VERIFY(admin.control(2, 0, Control::drain).state == DRM_AIGPU_SLICE_DRAINING);
  DRIVER_ERROR(-ENOSPC, a.reserve(request()));
  auto region = lease.allocate(31, Domain::local).map();
  lease = {};
  VERIFY(!a.cleanup().leases);
  fill(region, 7);
  VERIFY(region.read() == Bytes(31, 7));
  region = {};
  auto freed = a.cleanup();
  VERIFY(freed.leases == 1 && freed.objects == 1 && freed.mappings == 1 && !freed.errors);
  VERIFY(admin.snapshot().slices[0].state == DRM_AIGPU_SLICE_STOPPED);
  VERIFY(admin.control(2, 0, Control::resume).state == DRM_AIGPU_SLICE_ACTIVE);
  VERIFY(admin.control(2, 1, Control::reset).state == DRM_AIGPU_SLICE_FAULTED);
  VERIFY(other.info().state == DRM_AIGPU_CONTEXT_LOST);
  DRIVER_ERROR(-EIO, other.allocate(20, Domain::system));
  auto events = b.events();
  VERIFY(events.count > 0 && events.skipped == 0);
  b.acknowledge(events.cursor);
  VERIFY(!b.events(events.cursor).count);
  other = {};
  VERIFY(admin.control(2, 1, Control::resume).state == DRM_AIGPU_SLICE_ACTIVE);
  VERIFY(admin.configure(2, {}) == 3);
  DRIVER_ERROR(-ESTALE, a.reserve(fixed));
  board.audit();
}

drm_aigpu_sample reading(std::uint32_t index, std::uint32_t power) {
  drm_aigpu_sample sample{};
  sample.sequence = index;
  sample.timestamp_ns = std::uint64_t(index) * 100000000;
  sample.valid = DRM_AIGPU_SENSOR_POWER;
  sample.power_uw = power;
  return sample;
}

void metrics() {
  drm_aigpu_limits limits{};
  limits.sensors = DRM_AIGPU_SENSOR_POWER;
  limits.features = DRM_AIGPU_HEALTH_ECC;
  limits.power_limit_uw = 300000000;
  limits.power_hysteresis_uw = 10000000;
  auto board = MockDevice::create(resources(), 4, limits);
  auto admin = board.open(0, true);
  auto file = board.open(100);
  auto lease = file.reserve(request());
  DRIVER_ERROR(-EPERM, file.health());
  Monitor monitor(admin, 100000000);
  auto alias = monitor;
  VERIFY(!monitor.snapshot().average_uw);
  DRIVER_ERROR(-EINVAL, monitor.poll(0));
  board.publish(reading(1, 200000000));
  board.publish(reading(2, 300000000));
  auto spike = reading(3, 400000000);
  spike.ecc = DRM_AIGPU_ECC_UNCORRECTABLE;
  spike.unit = DRM_AIGPU_UNIT_CHANNEL;
  spike.index = 0;
  spike.count = 1;
  spike.syndrome = 0x73;
  spike.row = 0x800;
  board.publish(spike);
  auto latest = admin.health();
  VERIFY(latest.quarantined.channels == 1 && latest.last.affected_slices == 1);
  VERIFY(lease.info().state == DRM_AIGPU_CONTEXT_LOST);
  DRIVER_ERROR(-EAGAIN, admin.recover(latest, latest.quarantined));
  auto first = monitor.poll(2);
  VERIFY(first.consumed == 2 && first.cursor == 2 && !first.summary.uncorrectable);
  VERIFY(first.summary.energy_uj == 25000000 && first.average_uw == 250000000);
  auto second = alias.poll();
  VERIFY(second.consumed == 1 && second.cursor == 3 && second.summary.uncorrectable == 1);
  VERIFY(second.summary.energy_uj == 60000000 && second.average_uw == 300000000);
  VERIFY(monitor.snapshot().cursor == 3 && !monitor.poll().consumed);
  board.publish(reading(4, 200000000));
  DRIVER_ERROR(-ESTALE, admin.recover(latest, latest.quarantined));
  latest = admin.health();
  DRIVER_ERROR(-EBUSY, admin.recover(latest, latest.quarantined));
  lease = {};
  VERIFY(admin.recover(latest, latest.quarantined) == latest.generation + 1);
  VERIFY(admin.control(1, 0, Control::resume).state == DRM_AIGPU_SLICE_ACTIVE);
  VERIFY(file.reserve(request()).info().state == DRM_AIGPU_CONTEXT_READY);
  board.audit();
}

struct Transport {
  ag_mock_device* device = nullptr;
  ag_mock_file* file = nullptr;
  bool corrupt = false;

  Transport() {
    auto model = resources();
    ag_pci_image image{};
    VERIFY(!ag_mock_image(&model, &image));
    VERIFY(!ag_mock_probe(&image, 4, &device));
    VERIFY(!ag_mock_open(device, 100, true, &file));
  }

  ~Transport() {
    VERIFY(!ag_mock_close(file));
    VERIFY(!ag_mock_destroy(device));
  }

  static int call(void* opaque, unsigned command, void* payload, std::size_t bytes) {
    auto& self = *static_cast<Transport*>(opaque);
    auto rc = ag_mock_ioctl(self.file, command, payload, bytes);
    if (!rc && self.corrupt && command == DRM_IOCTL_AIGPU_CONTEXT) {
      auto& context = *static_cast<drm_aigpu_context*>(payload);
      context.reservation.queues = 0;
    }
    return rc;
  }
};

void transport() {
  Region region;
  std::weak_ptr<Transport> alive;
  {
    auto state = std::make_shared<Transport>();
    alive = state;
    ag_endpoint endpoint{state.get(), Transport::call};
    REJECT(Code::invalid_argument, File::connect(endpoint, {}));
    auto file = File::connect(endpoint, state);
    state->corrupt = true;
    DRIVER_ERROR(-EPROTO, file.reserve(request()));
    VERIFY(file.cleanup().leases == 1 && !file.cleanup().errors);
    state->corrupt = false;
    region = file.reserve(request()).allocate(11, Domain::system).map();
  }
  VERIFY(!alive.expired());
  fill(region, 39);
  VERIFY(region.read() == Bytes(11, 39));
  region = {};
  VERIFY(alive.expired());
}

void unplug() {
  auto board = device();
  auto file = board.open(100);
  auto region = file.reserve(request()).allocate(8, Domain::system).map();
  board.unplug();
  DRIVER_ERROR(-ENODEV, file.snapshot());
  DRIVER_ERROR(-ENODEV, region.read());
  region = {};
  auto cleanup = file.cleanup();
  VERIFY(cleanup.errors == 3 && cleanup.last_error == -ENODEV);
  VERIFY(cleanup.leases == 1 && cleanup.objects == 1 && cleanup.mappings == 1);
}

} // namespace

int main() {
  invalid();
  placement();
  metrics();
  transport();
  unplug();
  return pass("device");
}
