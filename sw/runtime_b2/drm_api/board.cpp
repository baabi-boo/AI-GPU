// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;

namespace aigpu::b2::capi::driver {

thread_local aigpuDrmFailure failure{};

} // namespace aigpu::b2::capi::driver

uint32_t aigpuDrmApiVersion(void) {
  return AIGPU_DRM_API_VERSION;
}

const aigpuDrmFailure* aigpuDrmLastFailure(void) {
  return &driver::failure;
}

aigpuResult aigpuDrmBoardCreate(const drm_aigpu_resources* resources, uint32_t vectors,
                               const drm_aigpu_limits* sensors, aigpuDrmBoard* board) {
  return driver::object<MockDevice>(board, [&] {
    std::optional<drm_aigpu_limits> limits;
    if (sensors) {
      limits = *sensors;
    }
    return MockDevice::create(input(resources), vectors, limits);
  });
}

aigpuResult aigpuDrmBoardOpen(aigpuDrmBoard board, uint32_t uid, uint32_t administrator,
                             aigpuDrmFile* file) {
  return driver::object<File>(file, [&] {
    return get<MockDevice>(board)->open(uid, flag(administrator));
  });
}

aigpuResult aigpuDrmBoardPublish(aigpuDrmBoard board, const drm_aigpu_sample* sample) {
  return driver::call([&] { get<MockDevice>(board)->publish(input(sample)); });
}

aigpuResult aigpuDrmBoardAudit(aigpuDrmBoard board) {
  return driver::call([&] { get<MockDevice>(board)->audit(); });
}

aigpuResult aigpuDrmBoardUnplug(aigpuDrmBoard board) {
  return driver::call([&] { get<MockDevice>(board)->unplug(); });
}

aigpuResult aigpuDrmFileSnapshot(aigpuDrmFile file, ag_snapshot* inventory) {
  return driver::query(inventory, [&] { return get<File>(file)->snapshot(); });
}

aigpuResult aigpuDrmFileEvents(aigpuDrmFile file, uint64_t after, ag_event_batch* batch) {
  return driver::query(batch, [&] { return get<File>(file)->events(after); });
}

aigpuResult aigpuDrmFileAcknowledge(aigpuDrmFile file, uint64_t through) {
  return driver::call([&] { get<File>(file)->acknowledge(through); });
}

aigpuResult aigpuDrmFileConfigure(aigpuDrmFile file, uint64_t revision, size_t count,
                                 const drm_aigpu_slice_spec* slices, uint64_t* next) {
  return driver::query(next, [&] {
    check_array(slices, count, DRM_AIGPU_MAX_SLICES);
    std::vector<drm_aigpu_slice_spec> values;
    if (count) {
      values.assign(slices, slices + count);
    }
    return get<File>(file)->configure(revision, values);
  });
}

aigpuResult aigpuDrmFileControl(aigpuDrmFile file, uint64_t revision, uint32_t index,
                               uint32_t operation, drm_aigpu_slice* slice) {
  return driver::query(slice, [&] {
    auto action = choice(operation, Control::resume, "unknown slice control");
    return get<File>(file)->control(revision, index, action);
  });
}

aigpuResult aigpuDrmFileHealth(aigpuDrmFile file, drm_aigpu_health* health) {
  return driver::query(health, [&] { return get<File>(file)->health(); });
}

aigpuResult aigpuDrmFileRecover(aigpuDrmFile file, const drm_aigpu_health* snapshot,
                               const drm_aigpu_quarantine* clear, uint64_t* generation) {
  return driver::query(generation, [&] {
    return get<File>(file)->recover(input(snapshot), input(clear));
  });
}

aigpuResult aigpuDrmFileCleanup(aigpuDrmFile file, aigpuDrmCleanup* stats) {
  return driver::query(stats, [&] {
    auto c = get<File>(file)->cleanup();
    return aigpuDrmCleanup{c.leases, c.objects, c.mappings, c.queues, c.errors, c.last_error};
  });
}
