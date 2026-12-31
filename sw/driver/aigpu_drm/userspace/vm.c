// SPDX-License-Identifier: Apache-2.0
#include "internal.h"

#include <aigpu/memory.h>
#include <stdint.h>

static int ag_aligned(__u64 value) {
  return value % DRM_AIGPU_PAGE_BYTES == 0;
}

static int ag_verify_map(const struct ag_vm_snapshot *snapshot) {
  __u64 previous = DRM_AIGPU_VA_BEGIN;
  __u64 used = 0;
  __u32 i;

  if (!snapshot || !snapshot->memory.revision || snapshot->memory.mappings > DRM_AIGPU_MAX_MAPPINGS) {
    return -EINVAL;
  }
  for (i = 0; i < snapshot->memory.mappings; ++i) {
    const struct drm_aigpu_binding *mapping = &snapshot->mappings[i];

    if (mapping->operation != DRM_AIGPU_BIND_MAP || !mapping->object || !mapping->bytes
        || !ag_aligned(mapping->address) || !ag_aligned(mapping->offset) || !ag_aligned(mapping->bytes)
        || mapping->address < previous || mapping->address >= DRM_AIGPU_VA_END
        || mapping->bytes > DRM_AIGPU_VA_END - mapping->address
        || mapping->offset > UINT64_MAX - mapping->bytes
        || (mapping->access != DRM_AIGPU_ACCESS_READ
            && mapping->access != (DRM_AIGPU_ACCESS_READ | DRM_AIGPU_ACCESS_WRITE))) {
      return -EINVAL;
    }
    previous = mapping->address + mapping->bytes;
    used += mapping->bytes;
  }
  return snapshot->memory.virtual_bytes == used ? 0 : -EINVAL;
}

static int ag_read_map(const struct ag_endpoint *endpoint, __u64 context, struct ag_vm_snapshot *out) {
  struct drm_aigpu_memory latest;
  __u32 i;
  int rc = ag_memory_info(endpoint, context, &out->memory);

  if (rc) {
    return rc;
  }
  for (i = 0; i < out->memory.mappings; ++i) {
    struct drm_aigpu_translation entry = {
      .context = context,
      .revision = out->memory.revision,
      .operation = DRM_AIGPU_VM_INDEX,
      .index = i,
    };

    rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_TRANSLATE, &entry, sizeof(entry));
    if (rc) {
      return rc;
    }
    if (entry.index != i || entry.context != context || entry.revision != out->memory.revision) {
      return -EPROTO;
    }
    out->mappings[i] = entry.mapping;
  }
  rc = ag_memory_info(endpoint, context, &latest);
  if (rc) {
    return rc;
  }
  if (latest.revision != out->memory.revision) {
    return -ESTALE;
  }
  if (latest.mappings != out->memory.mappings || ag_verify_map(out)) {
    return -EPROTO;
  }
  return 0;
}

int ag_vm_read(const struct ag_endpoint *endpoint, __u64 context, struct ag_vm_snapshot *out) {
  unsigned int attempt;

  if (!out) {
    return -EINVAL;
  }
  for (attempt = 0; attempt < AG_ATTEMPTS; ++attempt) {
    struct ag_vm_snapshot snapshot = {0};
    int rc = ag_read_map(endpoint, context, &snapshot);

    if (rc == -ESTALE) {
      continue;
    }
    if (!rc) {
      *out = snapshot;
    }
    return rc;
  }
  return -EAGAIN;
}

static int ag_gap_valid(const struct ag_gap *gap) {
  if (!gap || gap->begin < DRM_AIGPU_VA_BEGIN || gap->end > DRM_AIGPU_VA_END || gap->end <= gap->begin
      || !gap->bytes || !ag_aligned(gap->begin) || !ag_aligned(gap->end) || !ag_aligned(gap->bytes)
      || !ag_aligned(gap->before) || !ag_aligned(gap->after) || !ag_aligned(gap->alignment)
      || !gap->alignment || (gap->alignment & (gap->alignment - 1)) || (gap->high != 0 && gap->high != 1)) {
    return 0;
  }
  return 1;
}

static __u64 ag_gap_fit(const struct ag_gap *gap, __u64 first, __u64 end) {
  __u64 mask = gap->alignment - 1;
  __u64 available;
  __u64 low;
  __u64 high;

  if (first < gap->begin) {
    first = gap->begin;
  }
  if (end > gap->end) {
    end = gap->end;
  }
  if (first >= end) {
    return 0;
  }
  available = end - first;
  if (gap->before > available || gap->after > available - gap->before
      || gap->bytes > available - gap->before - gap->after) {
    return 0;
  }
  low = (first + gap->before + mask) & ~mask;
  high = (end - gap->after - gap->bytes) & ~mask;
  if (low > high) {
    return 0;
  }
  return gap->high ? high : low;
}

int ag_vm_gap(const struct ag_vm_snapshot *snapshot, const struct ag_gap *gap, __u64 *address) {
  __u64 previous = DRM_AIGPU_VA_BEGIN;
  __u64 selected = 0;
  __u32 i;

  if (!address || !ag_gap_valid(gap) || ag_verify_map(snapshot)) {
    return -EINVAL;
  }
  for (i = 0; i <= snapshot->memory.mappings; ++i) {
    const struct drm_aigpu_binding *next = i < snapshot->memory.mappings ? &snapshot->mappings[i] : NULL;
    __u64 candidate = ag_gap_fit(gap, previous, next ? next->address : DRM_AIGPU_VA_END);

    if (candidate) {
      selected = candidate;
      if (!gap->high) {
        break;
      }
    }
    if (next) {
      previous = next->address + next->bytes;
    }
  }
  if (!selected) {
    return -ENOSPC;
  }
  *address = selected;
  return 0;
}

int ag_vm_check(const struct ag_vm_snapshot *snapshot, __u64 address, __u64 bytes, __u32 access) {
  __u64 end;
  __u32 i;

  if (!access || (access & ~(DRM_AIGPU_ACCESS_READ | DRM_AIGPU_ACCESS_WRITE)) || !bytes
      || ag_verify_map(snapshot)) {
    return -EINVAL;
  }
  if (address < DRM_AIGPU_VA_BEGIN || address >= DRM_AIGPU_VA_END || bytes > DRM_AIGPU_VA_END - address) {
    return -EFAULT;
  }
  end = address + bytes;
  for (i = 0; i < snapshot->memory.mappings; ++i) {
    const struct drm_aigpu_binding *mapping = &snapshot->mappings[i];

    if (mapping->address > address) {
      return -EFAULT;
    }
    if (mapping->address + mapping->bytes <= address) {
      continue;
    }
    if (access & ~mapping->access) {
      return -EACCES;
    }
    address = mapping->address + mapping->bytes;
    if (address >= end) {
      return 0;
    }
  }
  return -EFAULT;
}

int ag_vm_apply(const struct ag_endpoint *endpoint, __u64 context, __u64 *revision,
                const struct drm_aigpu_binding *bindings, size_t count) {
  struct drm_aigpu_bind bind = {0};
  int rc;

  if (!revision || !*revision || !bindings || !count || count > DRM_AIGPU_MAX_BINDS) {
    return -EINVAL;
  }
  bind.context = context;
  bind.revision = *revision;
  bind.count = count;
  memcpy(bind.actions, bindings, count * sizeof(*bindings));
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_BIND, &bind, sizeof(bind));
  if (!rc) {
    if (bind.context != context || bind.revision <= *revision) {
      return -EPROTO;
    }
    *revision = bind.revision;
  }
  return rc;
}

int ag_vm_insert(const struct ag_endpoint *endpoint, __u64 context, __u64 object, __u64 offset,
                 __u32 access, const struct ag_gap *gap, __u64 *address, __u64 *revision) {
  unsigned int attempt;

  if (!object || !address || !revision || address == revision || !ag_gap_valid(gap)) {
    return -EINVAL;
  }
  for (attempt = 0; attempt < AG_ATTEMPTS; ++attempt) {
    struct ag_vm_snapshot snapshot;
    struct drm_aigpu_binding binding = {
      .bytes = gap->bytes,
      .object = object,
      .offset = offset,
      .operation = DRM_AIGPU_BIND_MAP,
      .access = access,
    };
    int rc = ag_vm_read(endpoint, context, &snapshot);

    if (!rc) {
      rc = ag_vm_gap(&snapshot, gap, &binding.address);
    }
    if (rc) {
      return rc;
    }
    rc = ag_vm_apply(endpoint, context, &snapshot.memory.revision, &binding, 1);
    if (rc == -ESTALE) {
      continue;
    }
    if (!rc) {
      *address = binding.address;
      *revision = snapshot.memory.revision;
    }
    return rc;
  }
  return -EAGAIN;
}
