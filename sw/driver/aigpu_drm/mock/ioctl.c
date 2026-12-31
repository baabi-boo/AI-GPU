// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include <aigpu/control.h>
#include <uapi/drm/aigpu_attest.h>
#include <uapi/drm/aigpu_service.h>
#include <uapi/drm/aigpu_checkpoint.h>
#include <uapi/drm/aigpu_queue.h>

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
  struct drm_aigpu_queue queue;
  struct drm_aigpu_submit submit;
  struct drm_aigpu_doorbell doorbell;
  struct drm_aigpu_inspect inspect;
  struct drm_aigpu_step step;
  struct drm_aigpu_health health;
  struct drm_aigpu_health_log health_log;
  struct drm_aigpu_recover recover;
  struct drm_aigpu_attest_info attest_info;
  struct drm_aigpu_attest attest;
  struct drm_aigpu_cache cache;
  struct drm_aigpu_tier tier;
  struct drm_aigpu_trim trim;
  struct drm_aigpu_service service;
  struct drm_aigpu_page_image image;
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
  if (ag_notifies(command, &request, rc)) {
    pthread_cond_broadcast(&device->changed);
  }
  pthread_mutex_unlock(&device->lock);
  if (!rc) {
    memcpy(payload, &request, bytes);
  }
  return rc;
}

static int ag_wait_locked(struct ag_mock_file *file, const struct timespec *deadline,
                          ag_mock_predicate result, const void *argument) {
  struct ag_mock_device *device = file->device;
  int rc = 0;

  for (;;) {
    int status;

    if (device->core.removed) {
      return -ENODEV;
    }
    status = result(file, argument);
    if (status != -EINPROGRESS) {
      return status;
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

int ag_mock_wait_for(struct ag_mock_file *file, __u32 timeout_ms, ag_mock_predicate result,
                     const void *argument) {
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
  rc = ag_wait_locked(file, timeout_ms ? &deadline : NULL, result, argument);
  pthread_cleanup_pop(1);
  return rc;
}

static int ag_unread_event(struct ag_mock_file *file, const void *argument) {
  const struct ag_history *history = &file->core.history;

  (void)argument;
  return history->acknowledged != history->latest ? 0 : -EINPROGRESS;
}

int ag_mock_poll(struct ag_mock_file *file, __u32 timeout_ms) {
  return ag_mock_wait_for(file, timeout_ms, ag_unread_event, NULL);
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
