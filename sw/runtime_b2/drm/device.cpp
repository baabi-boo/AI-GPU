// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::drm {

using impl::Access;
using impl::check;
using impl::require;

namespace impl {

DeviceState::~DeviceState() {
  if (device) {
    ag_mock_destroy(device);
  }
}

FileState::~FileState() {
  if (mock) {
    ag_mock_close(mock);
  }
}

void FileState::reclaimed(std::uint64_t Cleanup::*field, int status) {
  Lock lock(mutex);
  accumulate(cleanup.*field);
  if (status) {
    accumulate(cleanup.errors);
    cleanup.last_error = status;
  }
}

} // namespace impl

MockDevice::MockDevice(std::shared_ptr<impl::DeviceState> state)
  : state_(std::move(state)) {
}

MockDevice MockDevice::probe(const ag_pci_image& image, std::uint32_t vectors,
                             std::optional<drm_aigpu_limits> limits) {
  auto state = std::make_shared<impl::DeviceState>();
  check(ag_mock_probe(&image, vectors, &state->device), "probe synthetic PCI function");
  if (limits) {
    check(ag_mock_health_enable(state->device, &*limits), "enable mock sensors");
  }
  return MockDevice(std::move(state));
}

MockDevice MockDevice::create(const drm_aigpu_resources& resources, std::uint32_t vectors,
                              std::optional<drm_aigpu_limits> limits) {
  ag_pci_image image{};
  check(ag_mock_image(&resources, &image), "build synthetic PCI image");
  return probe(image, vectors, limits);
}

File MockDevice::open(std::uint32_t uid, bool administrator) const {
  auto device = impl::valid(state_, "empty DRM mock device")->device;
  auto state = std::make_shared<impl::FileState>();
  state->lifetime = state_;
  check(ag_mock_open(device, uid, administrator, &state->mock), "open mock file");
  check(ag_mock_endpoint(state->mock, &state->api), "bind mock file");
  return File(std::move(state));
}

void MockDevice::publish(const drm_aigpu_sample& sample) const {
  auto device = impl::valid(state_, "empty DRM mock device")->device;
  check(ag_mock_health_publish(device, &sample), "publish mock sensor report");
}

void MockDevice::audit() const {
  auto device = impl::valid(state_, "empty DRM mock device")->device;
  check(ag_mock_audit(device), "audit mock device");
}

void MockDevice::unplug() const {
  auto device = impl::valid(state_, "empty DRM mock device")->device;
  check(ag_mock_unplug(device), "remove mock device");
}

File::File(std::shared_ptr<impl::FileState> state)
  : state_(std::move(state)) {
}

File File::connect(ag_endpoint endpoint, std::shared_ptr<void> lifetime) {
  require(lifetime && endpoint.request, Code::invalid_argument, "missing DRM transport or lifetime");
  auto state = std::make_shared<impl::FileState>();
  state->lifetime = std::move(lifetime);
  state->api = endpoint;
  return File(std::move(state));
}

ag_snapshot File::snapshot() const {
  const auto& file = *Access::state(*this);
  ag_snapshot snapshot{};
  check(ag_snapshot_read(&file.api, &snapshot), "read DRM device state");
  return snapshot;
}

ag_event_batch File::events(std::uint64_t after) const {
  const auto& file = *Access::state(*this);
  ag_event_batch result{};
  check(ag_events_read(&file.api, after, &result), "read DRM file events");
  return result;
}

void File::acknowledge(std::uint64_t cursor) const {
  const auto& file = *Access::state(*this);
  check(ag_events_ack(&file.api, cursor), "acknowledge DRM file events");
}

std::uint64_t File::configure(std::uint64_t revision,
                              const std::vector<drm_aigpu_slice_spec>& slices) const {
  const auto& file = *Access::state(*this);
  require(slices.size() <= DRM_AIGPU_MAX_SLICES, Code::out_of_range, "too many DRM slices");
  drm_aigpu_layout layout{};
  layout.revision = revision;
  layout.count = static_cast<std::uint32_t>(slices.size());
  std::copy(slices.begin(), slices.end(), layout.slices);
  impl::request(file.api, DRM_IOCTL_AIGPU_LAYOUT, layout, "configure DRM slices");
  if (revision == UINT64_MAX || layout.revision != revision + 1 || layout.count != slices.size()
      || layout.reserved || (!slices.empty() && std::memcmp(layout.slices, slices.data(),
                                                          slices.size() * sizeof(slices[0])))) {
    throw DriverError(-EPROTO, "verify DRM layout change");
  }
  return layout.revision;
}

drm_aigpu_slice File::control(std::uint64_t revision, std::uint32_t slot, Control action) const {
  const auto& file = *Access::state(*this);
  drm_aigpu_slice result{};
  result.revision = revision;
  result.index = slot;
  std::uint32_t command;
  switch (action) {
  case Control::drain:
    command = DRM_AIGPU_SLICE_DRAIN;
    break;
  case Control::reset:
    command = DRM_AIGPU_SLICE_RESET;
    break;
  case Control::resume:
    command = DRM_AIGPU_SLICE_RESUME;
    break;
  default:
    throw Error(Code::invalid_argument, "unknown DRM slice control");
  }
  result.operation = command;
  impl::request(file.api, DRM_IOCTL_AIGPU_SLICE, result, "change DRM slice state");
  auto expected = action == Control::resume ? DRM_AIGPU_SLICE_ACTIVE
                : action == Control::reset ? DRM_AIGPU_SLICE_FAULTED
                : result.contexts ? DRM_AIGPU_SLICE_DRAINING : DRM_AIGPU_SLICE_STOPPED;
  if (result.operation != command || result.index != slot || result.revision != revision
      || result.state != expected) {
    throw DriverError(-EPROTO, "verify DRM slice state");
  }
  return result;
}

Cleanup File::cleanup() const {
  auto& file = *Access::state(*this);
  impl::Lock lock(file.mutex);
  return file.cleanup;
}

} // namespace aigpu::b2::drm
