// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

static struct ag_record *ag_slot(struct ag_history *history, __u64 sequence) {
  return &history->records[(sequence - 1) % DRM_AIGPU_EVENT_DEPTH];
}

void ag_post(struct ag_file *file, __u32 type, __u32 slice, __u64 context, __u64 value) {
  struct ag_history *history = &file->history;
  struct ag_record *record;

  if (history->latest == AG_MAX_U64) {
    return;
  }
  ++history->latest;
  record = ag_slot(history, history->latest);
  record->sequence = history->latest;
  record->revision = file->device->revision;
  record->type = type;
  record->slice = slice;
  record->context = context;
  record->value = value;
}

void ag_slice_event(struct ag_device *device, __u32 type, __u32 slice, __u64 value) {
  struct ag_file *file;

  for (file = device->files; file; file = file->next) {
    if (ag_can_use(file, &device->slices[slice])) {
      ag_post(file, type, slice, 0, value);
    }
  }
}

int ag_interrupt(struct ag_device *device, __u32 vector) {
  struct ag_file *file;

  if (device->removed) {
    return -ENODEV;
  }
  if (vector >= device->inventory.link.active_vectors) {
    return -EINVAL;
  }
  for (file = device->files; file; file = file->next) {
    if (file->admin) {
      ag_post(file, DRM_AIGPU_EVENT_INTERRUPT, 0, 0, vector);
    }
  }
  return 0;
}

int ag_event_command(struct ag_file *file, struct drm_aigpu_event *request) {
  struct ag_history *history = &file->history;
  const struct ag_record *record;
  __u64 cursor = request->cursor;
  __u64 oldest;
  __u64 next;

  if (request->reserved || cursor > history->latest) {
    return -EINVAL;
  }
  if (request->operation == DRM_AIGPU_EVENT_ACK) {
    if (cursor < history->acknowledged) {
      return -ESTALE;
    }
    history->acknowledged = cursor;
    request->latest = history->latest;
    request->skipped = 0;
    request->sequence = 0;
    request->revision = 0;
    request->context = 0;
    request->value = 0;
    request->slice = 0;
    request->type = 0;
    return 0;
  }
  if (request->operation != DRM_AIGPU_EVENT_READ) {
    return -EINVAL;
  }
  if (cursor == history->latest) {
    return cursor == AG_MAX_U64 ? -EOVERFLOW : -EAGAIN;
  }
  oldest = history->latest > DRM_AIGPU_EVENT_DEPTH
         ? history->latest - DRM_AIGPU_EVENT_DEPTH + 1 : 1;
  next = cursor + 1 < oldest ? oldest : cursor + 1;
  record = ag_slot(history, next);
  request->latest = history->latest;
  request->skipped = next - 1 - cursor;
  request->sequence = record->sequence;
  request->revision = record->revision;
  request->context = record->context;
  request->value = record->value;
  request->slice = record->slice;
  request->type = record->type;
  return 0;
}
