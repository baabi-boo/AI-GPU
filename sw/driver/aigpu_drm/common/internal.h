/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_COMMON_INTERNAL_H
#define AIGPU_COMMON_INTERNAL_H

#ifdef __KERNEL__
#include <linux/errno.h>
#include <linux/math64.h>
#include <linux/string.h>
#include <linux/types.h>
#else
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>
#endif

#include <aigpu/pci.h>
#include "../health/state.h"

#define AG_MAX_U64 (~(__u64)0)
#define AG_MAX_FILES 1024U

struct ag_device;
struct ag_file;
struct ag_space;
struct ag_attester;

struct ag_slice {
  struct drm_aigpu_slice_spec spec;
  struct drm_aigpu_reservation used;
  __u64 resets;
  __u32 state;
  __u32 contexts;
};

struct ag_context {
  struct ag_space *space;
  struct drm_aigpu_reservation reservation;
  __u64 handle;
  __u32 slice;
  __u32 state;
};

struct ag_record {
  __u64 sequence;
  __u64 revision;
  __u64 context;
  __u64 value;
  __u32 slice;
  __u32 type;
};

struct ag_history {
  __u64 latest;
  __u64 acknowledged;
  struct ag_record records[DRM_AIGPU_EVENT_DEPTH];
};

struct ag_file {
  struct ag_file *next;
  struct ag_device *device;
  __u32 uid;
  bool admin;
  struct ag_context contexts[DRM_AIGPU_MAX_CONTEXTS];
  struct ag_history history;
};

/* The enclosing adapter serializes all entry points, including removal. */
struct ag_device {
  struct ag_pci_inventory inventory;
  struct ag_health_state health;
  __u64 capabilities;
  __u64 revision;
  __u64 next_context;
  __u64 next_object;
  __u64 next_queue;
  __u64 resident_bytes;
  __u64 saved_bytes;
  __u64 encoded_bytes;
  __u32 table_pages;
  __u32 slice_count;
  __u32 file_count;
  struct ag_slice slices[DRM_AIGPU_MAX_SLICES];
  struct ag_file *files;
  struct ag_attester *attester;
  bool opened;
  bool removed;
};

static inline bool ag_can_use(const struct ag_file *file, const struct ag_slice *slice) {
  return file->admin || slice->spec.owner_uid == DRM_AIGPU_PUBLIC
      || file->uid == slice->spec.owner_uid;
}

static inline bool ag_page_aligned(__u64 value) {
  return (value & (DRM_AIGPU_PAGE_BYTES - 1)) == 0;
}

static inline __u32 ag_count_bits(__u64 mask) {
  __u32 count = 0;

  while (mask) {
    ++count;
    mask &= mask - 1;
  }
  return count;
}

/* Require an exact page allocation per channel. Use the kernel's
 * supported 64-by-32 divider on architectures without native division. */
static inline __u64 ag_channel_bytes(const struct drm_aigpu_resources *resources) {
  __u64 pages = resources->local_bytes / DRM_AIGPU_PAGE_BYTES;
  __u32 count = ag_count_bits(resources->channels);
  __u32 remainder;
  __u64 quotient;

  if (!count) {
    return 0;
  }
#ifdef __KERNEL__
  quotient = div_u64_rem(pages, count, &remainder);
#else
  quotient = pages / count;
  remainder = pages % count;
#endif
  return remainder ? 0 : quotient * DRM_AIGPU_PAGE_BYTES;
}

int ag_start(struct ag_device *device, const struct ag_pci_inventory *inventory,
             __u64 capabilities, __u16 vectors);
int ag_attach(struct ag_device *device, struct ag_file *file, __u32 uid, bool admin);
void ag_detach(struct ag_file *file);
void ag_unplug(struct ag_device *device);
int ag_check(const struct ag_device *device);
int ag_command_size(unsigned int command);
bool ag_notifies(unsigned int command, const void *payload, int status);
int ag_ioctl(struct ag_file *file, unsigned int command, void *payload, size_t bytes);
void ag_default_layout(struct ag_device *device);
int ag_apply_layout(struct ag_file *file, struct drm_aigpu_layout *layout);
int ag_slice_command(struct ag_file *file, struct drm_aigpu_slice *request);
int ag_context_command(struct ag_file *file, struct drm_aigpu_context *request);
struct ag_context *ag_find_context(struct ag_file *file, __u64 handle);
void ag_drop_context(struct ag_file *file, struct ag_context *context);
void ag_invalidate_contexts(struct ag_device *device, __u32 index);
int ag_event_command(struct ag_file *file, struct drm_aigpu_event *request);
void ag_post(struct ag_file *file, __u32 type, __u32 slice, __u64 context, __u64 value);
void ag_slice_event(struct ag_device *device, __u32 type, __u32 slice, __u64 value);
int ag_interrupt(struct ag_device *device, __u32 vector);

#endif
