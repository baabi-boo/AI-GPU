/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_MOCK_CLAIMS_H
#define AIGPU_MOCK_CLAIMS_H

#include <uapi/drm/aigpu_attest.h>

/* Decoded, native-endian fields. Hash all allocation bytes including
 * page padding. For managed storage domain denotes the allocation
 * class, independent of the placement of each individual page. */
struct ag_measurement {
  __u64 handle;
  __u64 version;
  __u64 bytes;
  __u32 domain;
  __u32 role;
  __u8 digest[DRM_AIGPU_DIGEST_BYTES];
};

struct ag_claims {
  struct drm_aigpu_identity identity;
  __u64 sequence;
  __u64 context;
  __u64 revision;
  __u32 slice;
  __u32 uid;
  __u32 owner_uid;
  __u32 administrator;
  __u32 contexts;
  __u32 count;
  __u64 resets;
  __u64 capabilities;
  struct drm_aigpu_resources resources;
  struct drm_aigpu_reservation reservation;
  __u8 nonce[DRM_AIGPU_NONCE_BYTES];
  __u8 report_data[DRM_AIGPU_REPORT_BYTES];
  struct ag_measurement objects[DRM_AIGPU_ATTEST_OBJECTS];
};

#endif
