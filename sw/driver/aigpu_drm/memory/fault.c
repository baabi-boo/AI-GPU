// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "memory.h"

static void ag_notify_fault(struct ag_space *space, __u32 type) {
  ag_post(space->file, type, space->context->slice, space->context->handle, space->fault.ticket);
}

int ag_raise_fault(struct ag_space *space, const struct ag_object *object, __u64 offset,
                   __u64 address, __u32 access) {
  struct ag_fault *fault = &space->fault;
  __u64 page = offset - offset % DRM_AIGPU_PAGE_BYTES;

  if (fault->ticket) {
    if (fault->object != object->handle || fault->offset != page) {
      return -EBUSY;
    }
    fault->repeats = ag_saturate_add(fault->repeats, 1);
    return -EAGAIN;
  }
  if (space->fault_count == AG_MAX_U64) {
    return -EOVERFLOW;
  }
  fault->ticket = ++space->fault_count;
  fault->object = object->handle;
  fault->offset = page;
  fault->address = address;
  fault->revision = address ? space->revision : 0;
  fault->access = access;
  ag_notify_fault(space, DRM_AIGPU_EVENT_FAULT);
  return -EAGAIN;
}

void ag_complete_fault(struct ag_space *space, bool resolved) {
  if (space->fault.ticket) {
    ag_notify_fault(space, resolved ? DRM_AIGPU_EVENT_RESOLVED : DRM_AIGPU_EVENT_CANCELED);
    memset(&space->fault, 0, sizeof(space->fault));
  }
}

static void ag_fault_report(const struct ag_fault *fault, struct drm_aigpu_fault *request) {
  request->ticket = fault->ticket;
  request->object = fault->object;
  request->page_offset = fault->offset;
  request->address = fault->address;
  request->revision = fault->revision;
  request->repeats = fault->repeats;
  request->access = fault->access;
}

int ag_fault_command(struct ag_file *file, struct drm_aigpu_fault *request) {
  struct ag_space *space;
  struct ag_fault fault;
  int rc;

  if (request->reserved || request->operation > DRM_AIGPU_FAULT_CANCEL
      || ((request->operation == DRM_AIGPU_FAULT_RESOLVE) != (request->domain != 0))) {
    return -EINVAL;
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  fault = space->fault;
  if (request->operation == DRM_AIGPU_FAULT_GET) {
    if (!fault.ticket) {
      return -ENOENT;
    }
  } else {
    if (!fault.ticket || request->ticket != fault.ticket) {
      return -ESTALE;
    }
    if (request->operation == DRM_AIGPU_FAULT_RESOLVE) {
      struct ag_object *object = ag_object_find(space, fault.object);

      if (!object) {
        return -EUCLEAN;
      }
      rc = ag_set_residency(space, object, fault.offset, DRM_AIGPU_PAGE_BYTES, request->domain);
      if (rc) {
        return rc;
      }
    } else {
      ag_complete_fault(space, false);
    }
  }
  ag_fault_report(&fault, request);
  return 0;
}
