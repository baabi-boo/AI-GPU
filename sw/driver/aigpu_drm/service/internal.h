/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_SERVICE_INTERNAL_H
#define AIGPU_SERVICE_INTERNAL_H

#include "../tier/internal.h"
#include "balance.h"

#if DRM_AIGPU_SERVICE_PAGES > DRM_AIGPU_TRIM_PAGES
#error "Per-domain victim lists must cover the maximum service demand"
#endif

/* Only live during the ioctl. Ownership stays under the device lock. */
struct ag_service_work {
  struct ag_page *working_set[DRM_AIGPU_SERVICE_PAGES];
  struct ag_backing prepared[DRM_AIGPU_SERVICE_PAGES];
  struct ag_eviction selection;
};

int ag_describe_transfer(struct ag_space *space, struct drm_aigpu_service *service,
                         struct ag_service_work *work);
int ag_service_plan(struct ag_space *space, struct drm_aigpu_service *service,
                    struct ag_service_work *work);
int ag_service_command(struct ag_file *file, struct drm_aigpu_service *request);

#endif
