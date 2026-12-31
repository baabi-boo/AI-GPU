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

struct ag_mock_file {
  struct ag_file core;
  struct ag_mock_device *device;
};

#endif
