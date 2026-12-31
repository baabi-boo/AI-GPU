// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "balance.h"

bool ag_policy_valid(const struct drm_aigpu_service_policy *policy) {
  const __u32 flags = DRM_AIGPU_SERVICE_DRY_RUN | DRM_AIGPU_SERVICE_EVICT
      | DRM_AIGPU_SERVICE_CLEAN | DRM_AIGPU_SERVICE_FALLBACK;

  if (policy->reserved || (policy->flags & ~flags) || policy->priority > DRM_AIGPU_PRIORITY_MAX
      || (policy->domain && !ag_tier_domain(policy->domain))) {
    return false;
  }
  return (policy->flags & DRM_AIGPU_SERVICE_EVICT)
      || (!(policy->flags & DRM_AIGPU_SERVICE_CLEAN) && !policy->priority && !policy->oldest_through);
}

__u32 ag_service_preference(const struct drm_aigpu_service_policy *policy,
                            const struct drm_aigpu_page *page) {
  if (policy->domain) {
    return policy->domain;
  }
  return page->advice.preferred ? page->advice.preferred : DRM_AIGPU_DOMAIN_SYSTEM;
}

static __u32 ag_shortfall(__u32 requested, __u64 available) {
  __u64 pages = available / DRM_AIGPU_PAGE_BYTES;

  return pages >= requested ? 0 : requested - (__u32)pages;
}

static bool ag_better_balance(const struct ag_balance *plan, const struct ag_balance *best) {
  if (plan->evictions != best->evictions) {
    return plan->evictions < best->evictions;
  }
  if (plan->deviations != best->deviations) {
    return plan->deviations < best->deviations;
  }
  return plan->system > best->system;
}

/* Enumerate domain counts, not subsets of requested pages. A fixed
 * split forces a number of displacements in each domain. Either domain
 * can contribute additional victims for a global residency shortage. */
int ag_balance_pages(const struct drm_aigpu_headroom *free, __u32 preferred_system,
                     __u32 preferred_local, bool fallback, struct ag_balance *result) {
  struct ag_balance best = {0};
  __u32 pages, required, system;
  bool found = false;

  if (preferred_system > DRM_AIGPU_SERVICE_PAGES
      || preferred_local > DRM_AIGPU_SERVICE_PAGES - preferred_system) {
    return -E2BIG;
  }
  pages = preferred_system + preferred_local;
  if (!pages) {
    return -EINVAL;
  }
  required = ag_shortfall(pages, free->total_bytes);
  if ((__u64)free->eligible_system + free->eligible_local < required) {
    return -ENOSPC;
  }
  for (system = 0; system <= pages; ++system) {
    struct ag_balance plan;

    if (!fallback && system != preferred_system) {
      continue;
    }
    plan.system = system;
    plan.local = pages - system;
    plan.take_system = ag_shortfall(plan.system, free->system_bytes);
    plan.take_local = ag_shortfall(plan.local, free->local_bytes);
    if (plan.take_system > free->eligible_system || plan.take_local > free->eligible_local) {
      continue;
    }
    plan.evictions = plan.take_system + plan.take_local;
    if (plan.evictions < required) {
      plan.evictions = required;
    }
    plan.deviations = system >= preferred_system ? system - preferred_system
                                                : preferred_system - system;
    if (!found || ag_better_balance(&plan, &best)) {
      found = true;
      best = plan;
    }
  }
  if (!found) {
    return -EDQUOT;
  }
  *result = best;
  return 0;
}

/* Earlier pages in first-touch order keep their preference in an
 * oversubscribed domain. Assignment does not move resident pages. */
int ag_assign_pages(struct drm_aigpu_service *service, struct ag_balance *result) {
  const struct drm_aigpu_service_policy *policy = &service->policy;
  bool fallback = (policy->flags & DRM_AIGPU_SERVICE_FALLBACK) != 0;
  __u32 system = 0, local = 0, i;
  int rc;

  if (service->requests > DRM_AIGPU_SERVICE_PAGES) {
    return -E2BIG;
  }
  for (i = 0; i < service->requests; ++i) {
    const struct drm_aigpu_page *page = &service->demand[i].before;

    if (!page->domain) {
      if (ag_service_preference(policy, page) == DRM_AIGPU_DOMAIN_SYSTEM) {
        ++system;
      } else {
        ++local;
      }
    }
  }
  rc = ag_balance_pages(&service->free, system, local, fallback, result);
  if (rc) {
    return rc;
  }
  service->assigned_system = result->system;
  service->assigned_local = result->local;
  service->deviations = result->deviations;
  service->displaced = result->evictions;
  system = result->system;
  local = result->local;
  for (i = 0; i < service->requests; ++i) {
    struct drm_aigpu_demand *demand = &service->demand[i];
    const struct drm_aigpu_page *page = &demand->before;

    if (page->domain) {
      demand->target = page->domain;
    } else if (ag_service_preference(policy, page) == DRM_AIGPU_DOMAIN_SYSTEM) {
      demand->target = system ? DRM_AIGPU_DOMAIN_SYSTEM : DRM_AIGPU_DOMAIN_LOCAL;
      if (system) {
        --system;
      }
    } else {
      demand->target = local ? DRM_AIGPU_DOMAIN_LOCAL : DRM_AIGPU_DOMAIN_SYSTEM;
      if (local) {
        --local;
      }
    }
  }
  return 0;
}
