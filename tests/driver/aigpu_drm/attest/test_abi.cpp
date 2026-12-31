// SPDX-License-Identifier: Apache-2.0
#include <aigpu/attest.h>
#include <aigpu/health.h>
#include <aigpu/memory.h>
#include <aigpu/queue.h>

#include <cerrno>
#include <cstddef>
#include <cstdio>
#include <type_traits>

static_assert(sizeof(drm_aigpu_identity) == 96);
static_assert(sizeof(drm_aigpu_attest_info) == 128);
static_assert(sizeof(drm_aigpu_challenge) == 216);
static_assert(sizeof(drm_aigpu_evidence) == 672);
static_assert(sizeof(drm_aigpu_attest) == 904);
static_assert(offsetof(drm_aigpu_attest, evidence) == 232);
static_assert(offsetof(drm_aigpu_challenge, objects) == 120);
static_assert(DRM_IOCTL_AIGPU_ATTEST == 0xc3886455U);
static_assert(DRM_IOCTL_AIGPU_ATTEST_INFO == 0xc0806454U);
static_assert(std::is_standard_layout_v<ag_claims>);
static_assert(std::is_trivially_copyable_v<ag_expectation>);

int main() {
  ag_verifier *verifier = nullptr;
  drm_aigpu_identity empty{};
  unsigned char measurement[DRM_AIGPU_DIGEST_BYTES]{};
  if (ag_attest_measure("manifest", 8, 8, measurement)
      || ag_verifier_new(&empty, {10, 1, 0}, &verifier) != -EINVAL) {
    return 1;
  }
  std::puts("aigpu_drm software evidence C++17 ABI PASS");
}
