// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include "../attest/format.h"
#include <aigpu/attest.h>

int ag_attest_discover(const struct ag_endpoint *endpoint, struct drm_aigpu_attest_info *out) {
  struct drm_aigpu_attest_info info = {0};
  int rc;

  if (!out) {
    return -EINVAL;
  }
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_ATTEST_INFO, &info, sizeof(info));
  if (rc) {
    return rc;
  }
  if (ag_identity_valid(&info.identity) || info.reserved[0] || info.reserved[1]) {
    return -EPROTO;
  }
  *out = info;
  return 0;
}

int ag_attest_collect(const struct ag_endpoint *endpoint, const struct drm_aigpu_challenge *challenge,
                      struct drm_aigpu_evidence *out) {
  struct drm_aigpu_attest request = {0};
  struct ag_claims claims;
  int rc;

  if (!out || ag_challenge_valid(challenge)) {
    return -EINVAL;
  }
  request.challenge = *challenge;
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_ATTEST, &request, sizeof(request));
  if (rc) {
    return rc;
  }
  if (memcmp(&request.challenge, challenge, sizeof(*challenge))
      || ag_decode_claims(request.evidence.payload, &claims) || ag_claims_match(&claims, challenge)) {
    return -EPROTO;
  }
  *out = request.evidence;
  return 0;
}
