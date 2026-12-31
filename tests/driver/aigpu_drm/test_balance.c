// SPDX-License-Identifier: Apache-2.0
#include "memory_fixture.h"
#include "../../../sw/driver/aigpu_drm/service/balance.h"

// Bit i selects SYSTEM for request i. Enumerate individual assignments
// and possible eviction counts, independently of the domain split search.
static unsigned population(unsigned mask) {
  unsigned count = 0;

  while (mask) {
    mask &= mask - 1;
    ++count;
  }
  return count;
}

static void check_split(const struct drm_aigpu_headroom *free, unsigned requests,
                        unsigned preferences, bool fallback) {
  unsigned best = UINT32_MAX;
  unsigned mask;
  unsigned preferred = population(preferences);
  struct ag_balance result;
  int rc = ag_balance_pages(free, preferred, requests - preferred, fallback, &result);

  for (mask = 0; mask < (1U << requests); ++mask) {
    unsigned system = population(mask);
    unsigned local = requests - system;
    unsigned delta = population(mask ^ preferences);
    unsigned a, b;

    if (delta && !fallback) {
      continue;
    }
    for (a = 0; a <= free->eligible_system; ++a) {
      if (system > free->system_bytes / PAGE + a) {
        continue;
      }
      for (b = 0; b <= free->eligible_local; ++b) {
        unsigned score = 64 * (a + b) + 8 * delta + local;

        if (local <= free->local_bytes / PAGE + b && requests <= free->total_bytes / PAGE + a + b
            && score < best) {
          best = score;
        }
      }
    }
  }
  if (best == UINT32_MAX) {
    CHECK(rc == -EDQUOT || rc == -ENOSPC);
    return;
  }
  CHECK(!rc);
  CHECK(result.evictions == best / 64);
  CHECK(result.deviations == best / 8 % 8);
  CHECK(result.local == best % 8 && result.system == requests - result.local);
  CHECK(result.take_system <= free->eligible_system && result.take_local <= free->eligible_local);
  CHECK(result.take_system + result.take_local <= result.evictions);
  CHECK(result.system <= free->system_bytes / PAGE + result.take_system);
  CHECK(result.local <= free->local_bytes / PAGE + result.take_local);
  CHECK(!result.take_local || result.local == free->local_bytes / PAGE + result.take_local);
  CHECK(!result.take_system || result.system == free->system_bytes / PAGE + result.take_system);
}

static void exhaustive(void) {
  struct drm_aigpu_headroom free = {0};
  unsigned requests, mask, state;

  for (state = 0; state < 256 * 7; ++state) {
    free.system_bytes = (state & 3) * PAGE;
    free.local_bytes = ((state >> 2) & 3) * PAGE;
    free.eligible_system = (state >> 4) & 3;
    free.eligible_local = (state >> 6) & 3;
    free.total_bytes = (state >> 8) * PAGE;
    for (requests = 1; requests <= 4; ++requests) {
      for (mask = 0; mask < (1U << requests); ++mask) {
        check_split(&free, requests, mask, false);
        check_split(&free, requests, mask, true);
      }
    }
  }
}

static void assignment(void) {
  struct drm_aigpu_service request = {
    .policy = { .flags = DRM_AIGPU_SERVICE_FALLBACK },
    .free = { .system_bytes = 4 * PAGE, .local_bytes = 2 * PAGE, .total_bytes = 6 * PAGE },
    .requests = 7,
  };
  struct ag_balance result;
  unsigned i;

  request.demand[1].before.domain = SYSTEM;
  for (i = 0; i < 6; i += 2) {
    request.demand[i].before.advice.preferred = LOCAL;
  }
  CHECK(!ag_assign_pages(&request, &result));
  CHECK(request.assigned_local == 2 && request.assigned_system == 4);
  CHECK(request.deviations == 1 && !request.displaced);
  for (i = 0; i < 7; ++i) {
    CHECK(request.demand[i].target == ((i == 0 || i == 2) ? LOCAL : SYSTEM));
  }
  request.policy.domain = SYSTEM;
  CHECK(!ag_assign_pages(&request, &result));
  CHECK(request.deviations == 2 && !request.displaced);
  for (i = 0; i < 7; ++i) {
    CHECK(request.demand[i].target == (i >= 5 ? LOCAL : SYSTEM));
  }
  request.policy.flags = 0;
  CHECK(ag_assign_pages(&request, &result) == -EDQUOT);
  request.requests = 33;
  CHECK(ag_assign_pages(&request, &result) == -E2BIG);
  CHECK(ag_balance_pages(&request.free, 0, 0, true, &result) == -EINVAL);
  CHECK(ag_balance_pages(&request.free, UINT32_MAX, 2, false, &result) == -E2BIG);
  CHECK(ag_balance_pages(&request.free, 32, 1, true, &result) == -E2BIG);
  request.free.eligible_local = request.free.eligible_system = UINT32_MAX;
  request.free.total_bytes = 0;
  CHECK(!ag_balance_pages(&request.free, 32, 0, true, &result));
  CHECK(result.evictions == 32 && result.take_system == 28 && !result.take_local);
  request.free.eligible_local = 0;
  request.free.eligible_system = 31;
  CHECK(ag_balance_pages(&request.free, 32, 0, true, &result) == -ENOSPC);
}

int main(void) {
  exhaustive();
  assignment();
  return pass("service domain placement and displacement optima");
}
