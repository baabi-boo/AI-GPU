// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include <aigpu/control.h>
#include <uapi/drm/aigpu_memory.h>

#include <time.h>

union ag_request {
  struct drm_aigpu_query query;
  struct drm_aigpu_layout layout;
  struct drm_aigpu_slice slice;
  struct drm_aigpu_context context;
  struct drm_aigpu_event event;
  struct drm_aigpu_memory memory;
  struct drm_aigpu_bo bo;
  struct drm_aigpu_bind bind;
  struct drm_aigpu_translation translation;
  struct drm_aigpu_transfer transfer;
  struct drm_aigpu_residency residency;
  struct drm_aigpu_fault fault;
};

int ag_mock_ioctl(struct ag_mock_file *file, unsigned int command, void *payload, size_t bytes) {
  struct ag_mock_device *device;
  union ag_request request;
  int size;
  int rc;

  if (!file || !payload) {
    return -EINVAL;
  }
  size = ag_command_size(command);
  if (size < 0) {
    return size;
  }
  if (bytes != (size_t)size || bytes > sizeof(request)) {
    return -EINVAL;
  }
  memcpy(&request, payload, bytes);
  device = file->device;
  pthread_mutex_lock(&device->lock);
  rc = ag_ioctl(&file->core, command, &request, bytes);
  if ((!rc && command != DRM_IOCTL_AIGPU_QUERY && command != DRM_IOCTL_AIGPU_EVENT)
      || (command == DRM_IOCTL_AIGPU_TRANSFER && rc == -EAGAIN)) {
    pthread_cond_broadcast(&device->changed);
  }
  pthread_mutex_unlock(&device->lock);
  if (!rc) {
    memcpy(payload, &request, bytes);
  }
  return rc;
}

static int ag_wait_locked(struct ag_mock_file *file, const struct timespec *deadline) {
  struct ag_mock_device *device = file->device;
  const struct ag_history *history = &file->core.history;
  int rc = 0;

  for (;;) {
    if (device->core.removed) {
      return -ENODEV;
    }
    if (history->acknowledged != history->latest) {
      return 0;
    }
    if (rc) {
      return -rc;
    }
    if (!deadline) {
      return -ETIMEDOUT;
    }
    rc = pthread_cond_timedwait(&device->changed, &device->lock, deadline);
  }
}

static void ag_unlock_waiter(void *arg) {
  pthread_mutex_unlock(arg);
}

int ag_mock_poll(struct ag_mock_file *file, __u32 timeout_ms) {
  struct timespec deadline;
  int rc;

  if (!file) {
    return -EINVAL;
  }
  if (clock_gettime(CLOCK_MONOTONIC, &deadline)) {
    return -errno;
  }
  deadline.tv_nsec += (long)(timeout_ms % 1000) * 1000000L;
  deadline.tv_sec += timeout_ms / 1000 + deadline.tv_nsec / 1000000000L;
  deadline.tv_nsec %= 1000000000L;
  pthread_mutex_lock(&file->device->lock);
  pthread_cleanup_push(ag_unlock_waiter, &file->device->lock);
  rc = ag_wait_locked(file, timeout_ms ? &deadline : NULL);
  pthread_cleanup_pop(1);
  return rc;
}

static int ag_mock_submit(void *opaque, unsigned int command, void *payload, size_t bytes) {
  return ag_mock_ioctl(opaque, command, payload, bytes);
}

int ag_mock_endpoint(struct ag_mock_file *file, struct ag_endpoint *endpoint) {
  if (!file || !endpoint) {
    return -EINVAL;
  }
  endpoint->opaque = file;
  endpoint->request = ag_mock_submit;
  return 0;
}
