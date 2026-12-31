/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_MOCK_INTERNAL_H
#define AIGPU_MOCK_INTERNAL_H

#include <aigpu/mock.h>
#include <pthread.h>
#include "../common/internal.h"

struct ag_mock_device {
  struct ag_device core;
  struct ag_pci_image image;
  __u64 pending;
  __u64 masked;
  pthread_mutex_t lock;
  pthread_cond_t changed;
};

struct ag_mock_executor;

struct ag_mock_file {
  struct ag_mock_executor *executors;
  struct ag_file core;
  struct ag_mock_device *device;
};

typedef int (*ag_mock_predicate)(struct ag_mock_file *file, const void *argument);
int ag_mock_wait_for(struct ag_mock_file *file, __u32 timeout_ms, ag_mock_predicate result,
                     const void *argument);

#endif
