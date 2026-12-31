// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "../memory/memory.h"
#include "../health/internal.h"
#include "../attest/internal.h"

/* Independently reconstruct all charges from live file contexts. The
 * caller takes the same lock used for ioctl dispatch and removal. */
static bool ag_consistent_history(const struct ag_file *file) {
  const struct ag_history *history = &file->history;
  __u32 i;

  if (history->acknowledged > history->latest) {
    return false;
  }
  for (i = 0; i < DRM_AIGPU_EVENT_DEPTH && i < history->latest; ++i) {
    __u64 sequence = history->latest - i;
    const struct ag_record *record = &history->records[(sequence - 1) % DRM_AIGPU_EVENT_DEPTH];

    if (record->sequence != sequence || !record->revision || record->revision > file->device->revision
        || !record->type || record->slice >= DRM_AIGPU_MAX_SLICES) {
      return false;
    }
  }
  return true;
}

static bool ag_consistent_context(const struct ag_file *file, const struct ag_context *context,
                                  struct drm_aigpu_reservation *sum) {
  const struct ag_slice *slice = &file->device->slices[context->slice];
  const struct drm_aigpu_reservation *usage = &context->reservation;
  const struct drm_aigpu_resources *resources = &slice->spec.resources;
  bool lost = slice->state == DRM_AIGPU_SLICE_FAULTED;

  if (context->state != (lost ? DRM_AIGPU_CONTEXT_LOST : DRM_AIGPU_CONTEXT_READY)
      || !ag_can_use(file, slice) || !usage->queues || (sum->queues & usage->queues)
      || (usage->queues & ~resources->queues) || !ag_page_aligned(usage->local_bytes)
      || !ag_page_aligned(usage->system_bytes)
      || usage->local_bytes > resources->local_bytes - sum->local_bytes
      || usage->system_bytes > resources->system_bytes - sum->system_bytes) {
    return false;
  }
  sum->queues |= usage->queues;
  sum->local_bytes += usage->local_bytes;
  sum->system_bytes += usage->system_bytes;
  return true;
}

int ag_check(const struct ag_device *device) {
  struct drm_aigpu_reservation sums[DRM_AIGPU_MAX_SLICES] = {0};
  __u32 contexts[DRM_AIGPU_MAX_SLICES] = {0};
  const struct ag_file *file;
  __u32 files = 0;
  __u32 i;

  if (!device->slice_count || device->slice_count > DRM_AIGPU_MAX_SLICES || !device->revision) {
    return -EUCLEAN;
  }
  for (file = device->files; file; file = file->next) {
    if (file->device != device || !ag_consistent_history(file) || ++files > AG_MAX_FILES) {
      return -EUCLEAN;
    }
    for (i = 0; i < DRM_AIGPU_MAX_CONTEXTS; ++i) {
      const struct ag_context *context = &file->contexts[i];
      __u32 index = context->slice;

      if (!context->handle) {
        continue;
      }
      if (index >= device->slice_count || !ag_consistent_context(file, context, &sums[index])) {
        return -EUCLEAN;
      }
      ++contexts[index];
    }
  }
  if (device->file_count != files) {
    return -EUCLEAN;
  }
  for (i = 0; i < device->slice_count; ++i) {
    const struct ag_slice *slice = &device->slices[i];

    if (slice->contexts != contexts[i] || slice->used.queues != sums[i].queues
        || slice->used.local_bytes != sums[i].local_bytes
        || slice->used.system_bytes != sums[i].system_bytes
        || slice->state < DRM_AIGPU_SLICE_ACTIVE || slice->state > DRM_AIGPU_SLICE_FAULTED
        || (slice->state == DRM_AIGPU_SLICE_DRAINING && !contexts[i])
        || (slice->state == DRM_AIGPU_SLICE_STOPPED && contexts[i])
        || (device->removed && slice->state != DRM_AIGPU_SLICE_FAULTED)) {
      return -EUCLEAN;
    }
  }
  if (ag_health_verify(device) || ag_attestation_check(device) || (files && !device->opened)) {
    return -EUCLEAN;
  }
  return ag_memory_verify(device);
}
