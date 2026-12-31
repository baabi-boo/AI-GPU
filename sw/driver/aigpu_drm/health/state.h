/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_HEALTH_STATE_H
#define AIGPU_HEALTH_STATE_H

#include <uapi/drm/aigpu_health.h>

struct ag_health_state {
  struct drm_aigpu_health status;
  struct drm_aigpu_observation observations[DRM_AIGPU_HEALTH_DEPTH];
};

/* Both observations must be individually validated and adjacent.
 * An all-zero previous observation represents the initial state. */
int ag_alarms_match(const struct drm_aigpu_limits *limits,
                    const struct drm_aigpu_observation *previous,
                    const struct drm_aigpu_observation *record);

#endif
