// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include "../queue/internal.h"
#include <aigpu/queue.h>

struct ag_mock_executor {
  struct ag_mock_file *file;
  struct ag_mock_executor *next;
  struct ag_executor_stats stats;
  pthread_t thread;
  __u64 context;
  bool stop;
  bool joining;
};

static int ag_ticket_ready(struct ag_mock_file *file, const void *argument) {
  const struct ag_ticket *ticket = argument;
  struct ag_space *space;
  const struct ag_queue *queue;
  int rc = ag_scheduler_open(&file->core, ticket->context, &space);

  if (rc) {
    return rc;
  }
  queue = ag_queue_find(space, ticket->queue);
  if (!queue) {
    return -ENOENT;
  }
  return ag_ticket_result(queue, ticket->sequence);
}

int ag_mock_wait(struct ag_mock_file *file, const struct ag_ticket *ticket, __u32 timeout_ms) {
  if (!ticket) {
    return -EINVAL;
  }
  return ag_mock_wait_for(file, timeout_ms, ag_ticket_ready, ticket);
}

static int ag_worker_step(struct ag_mock_executor *executor, bool *progress) {
  struct ag_mock_file *file = executor->file;
  struct ag_mock_device *device = file->device;
  struct ag_executor_stats *stats = &executor->stats;
  struct drm_aigpu_step step = {
    .context = executor->context,
    .budget = DRM_AIGPU_STEP_MAX,
  };
  __u64 latest = file->core.history.latest;
  int rc;

  if (device->core.removed) {
    return -ENODEV;
  }
  rc = ag_step_command(&file->core, &step);
  if (rc) {
    return rc;
  }
  stats->sweeps = ag_saturate_add(stats->sweeps, 1);
  stats->attempted = ag_saturate_add(stats->attempted, step.attempted);
  stats->completed = ag_saturate_add(stats->completed, step.moved);
  *progress = step.moved != 0;
  // A first fault or failure wakes event clients too. Do not broadcast
  // repeatedly on the same failed comparison. Other contexts may share
  // this wait channel and be blocked on their own independent counters.
  if (*progress || (step.failed & step.serviced) || latest != file->core.history.latest) {
    pthread_cond_broadcast(&device->changed);
  }
  return 0;
}

static void *ag_executor_main(void *argument) {
  struct ag_mock_executor *executor = argument;
  struct ag_mock_device *device = executor->file->device;
  struct ag_executor_stats *stats = &executor->stats;
  int rc = 0;

  pthread_mutex_lock(&device->lock);
  while (!executor->stop) {
    bool progress;

    rc = ag_worker_step(executor, &progress);
    if (rc) {
      break;
    }
    if (progress) {
      pthread_mutex_unlock(&device->lock);
      pthread_mutex_lock(&device->lock);
    } else {
      // The full sweep can visit every lane. No writes occurred, so
      // every remaining head needs an external change before a retry.
      stats->sleeps = ag_saturate_add(stats->sleeps, 1);
      rc = -pthread_cond_wait(&device->changed, &device->lock);
      if (rc) {
        break;
      }
    }
  }
  stats->exited = 1;
  stats->result = rc;
  pthread_cond_broadcast(&device->changed);
  pthread_mutex_unlock(&device->lock);
  return NULL;
}

static int ag_worker_attach(struct ag_mock_file *file, __u64 context,
                            struct ag_mock_executor *executor) {
  const struct ag_mock_executor *active;
  struct ag_space *space;
  int rc;

  if (file->device->core.removed) {
    return -ENODEV;
  }
  rc = ag_scheduler_open(&file->core, context, &space);
  if (rc) {
    return rc;
  }
  for (active = file->executors; active; active = active->next) {
    if (active->context == context) {
      return -EBUSY;
    }
  }
  executor->context = context;
  executor->file = file;
  rc = pthread_create(&executor->thread, NULL, ag_executor_main, executor);
  if (rc) {
    return -rc;
  }
  executor->next = file->executors;
  file->executors = executor;
  return 0;
}

int ag_mock_executor_start(struct ag_mock_file *file, __u64 context, struct ag_mock_executor **out) {
  struct ag_mock_executor *executor;
  int rc;

  if (!file || !out) {
    return -EINVAL;
  }
  executor = calloc(1, sizeof(*executor));
  if (!executor) {
    return -ENOMEM;
  }
  pthread_mutex_lock(&file->device->lock);
  rc = ag_worker_attach(file, context, executor);
  pthread_mutex_unlock(&file->device->lock);
  if (rc) {
    free(executor);
  } else {
    *out = executor;
  }
  return rc;
}

int ag_mock_executor_stats(struct ag_mock_executor *executor, struct ag_executor_stats *out) {
  if (!executor || !out) {
    return -EINVAL;
  }
  pthread_mutex_lock(&executor->file->device->lock);
  *out = executor->stats;
  pthread_mutex_unlock(&executor->file->device->lock);
  return 0;
}

static void ag_cancel_join(void *argument) {
  struct ag_mock_executor *executor = argument;
  struct ag_mock_device *device = executor->file->device;

  pthread_mutex_lock(&device->lock);
  executor->joining = false;
  pthread_mutex_unlock(&device->lock);
}

int ag_mock_executor_stop(struct ag_mock_executor *executor, struct ag_executor_stats *out) {
  struct ag_mock_executor **link;
  struct ag_mock_device *device;
  int rc;

  if (!executor) {
    return -EINVAL;
  }
  device = executor->file->device;
  pthread_mutex_lock(&device->lock);
  if (executor->joining) {
    pthread_mutex_unlock(&device->lock);
    return -EBUSY;
  }
  executor->joining = true;
  executor->stop = true;
  pthread_cond_broadcast(&device->changed);
  pthread_mutex_unlock(&device->lock);
  pthread_cleanup_push(ag_cancel_join, executor);
  rc = pthread_join(executor->thread, NULL);
  pthread_cleanup_pop(rc != 0);
  if (rc) {
    return -rc;
  }
  pthread_mutex_lock(&device->lock);
  link = &executor->file->executors;
  while (*link != executor) {
    link = &(*link)->next;
  }
  *link = executor->next;
  if (out) {
    *out = executor->stats;
  }
  pthread_mutex_unlock(&device->lock);
  free(executor);
  return 0;
}
