// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::partition {
namespace {

using detail::require;

bool affected(const SliceInfo& slice, const Incident& incident) {
  return slice.assignment.device == incident.device
      && slice.assignment.masks.overlaps(incident.masks);
}

} // namespace

Incident Fabric::quarantine(std::uint32_t device, Masks masks, std::uint32_t reason) const {
  detail::require_controller();
  auto& state = checked();
  Incident event;
  std::vector<std::shared_ptr<Context>> contexts;
  std::vector<std::shared_ptr<detail::Pool>> detached;
  {
    std::lock_guard<std::mutex> lock(state.mutex);
    state.refresh();
    state.require_revision();
    require(state.next_incident != 0, Code::out_of_range, "partition incident space exhausted");
    require(device < state.devices.size(), Code::out_of_range, "unknown device ordinal");
    require(reason && !masks.empty(), Code::invalid_argument, "incident requires reason and masks");
    require(state.devices[device].capacity.contains(masks), Code::invalid_argument,
            "incident outside device inventory");
    for (const auto& incident : state.incidents) {
      require(incident.device != device || !incident.masks.overlaps(masks), Code::busy,
              "resources already under quarantine");
    }
    event = {state.next_incident, device, masks, reason, {}};
    contexts.reserve(state.records.size());
    detached.reserve(state.records.size());
    event.affected.reserve(state.records.size());
    for (const auto& record : state.records) {
      if (affected(record->info, event)) {
        event.affected.push_back(record->info.context);
        if (auto context = record->context.lock()) {
          contexts.emplace_back(std::move(context));
        } else if (auto storage = record->pool.lock()) {
          detached.emplace_back(std::move(storage));
        }
      }
    }
    state.incidents.emplace_back(event);
    ++state.next_incident;
    state.advance();
    for (const auto& record : state.records) {
      auto& info = record->info;
      if (affected(info, event)) {
        if (info.phase == Phase::active) {
          info.phase = Phase::draining;
        }
        if (!info.incident) {
          info.incident = event.id;
          info.reason = Stop::quarantine;
        }
      }
    }
    // Stop every affected scheduler before joining any of them. An
    // unrelated context can keep processing while a callback drains.
    for (const auto& record : state.records) {
      if (affected(record->info, event)) {
        detail::Access::halt(record->controller, true);
      }
    }
  }
  for (const auto& context : contexts) {
    context->close();
  }
  for (const auto& pool : detached) {
    pool->wait_sealed();
  }
  std::lock_guard<std::mutex> lock(state.mutex);
  state.refresh();
  return event;
}

void Fabric::recover(std::uint64_t incident) const {
  auto& state = checked();
  std::lock_guard<std::mutex> lock(state.mutex);
  state.refresh();
  state.require_revision();
  const auto found = std::find_if(state.incidents.begin(), state.incidents.end(),
                                  [&](const Incident& item) { return item.id == incident; });
  require(found != state.incidents.end(), Code::invalid_handle, "unknown partition incident");
  for (const auto& record : state.records) {
    require(!affected(record->info, *found), Code::busy, "incident still has charged partitions");
  }
  state.incidents.erase(found);
  state.advance();
}

} // namespace aigpu::b2::partition
