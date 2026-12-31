/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_SERVICE_BALANCE_H
#define AIGPU_SERVICE_BALANCE_H

#ifdef __KERNEL__
#include <linux/errno.h>
#include <linux/types.h>
#else
#include <errno.h>
#include <stdbool.h>
#endif

#include <uapi/drm/aigpu_service.h>
#include "../tier/rules.h"

struct ag_balance {
  __u32 system;
  __u32 local;
  __u32 take_system;
  __u32 take_local;
  __u32 evictions;
  __u32 deviations;
};

bool ag_policy_valid(const struct drm_aigpu_service_policy *policy);
__u32 ag_service_preference(const struct drm_aigpu_service_policy *policy,
                            const struct drm_aigpu_page *page);
int ag_balance_pages(const struct drm_aigpu_headroom *free, __u32 preferred_system,
                     __u32 preferred_local, bool fallback, struct ag_balance *result);
int ag_assign_pages(struct drm_aigpu_service *service, struct ag_balance *result);

#endif
