/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_HEALTH_INTERNAL_CLIENT_H
#define AIGPU_HEALTH_INTERNAL_CLIENT_H

#include <aigpu/health.h>

int ag_validate_log(const struct drm_aigpu_limits *limits, const struct drm_aigpu_health_log *response);

#endif
