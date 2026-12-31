/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_ATTEST_H
#define AIGPU_DRM_ATTEST_H

#include <uapi/drm/aigpu_drm.h>

/* Explicit software-test provider. No hardware root of trust, secure
 * execution, device authentication or memory encryption is implied. */
#define DRM_AIGPU_CAP_MOCK_ATTEST (1ULL << 9)
#define DRM_AIGPU_PROVIDER_MOCK 1U
#define DRM_AIGPU_SIGN_ED25519 1U
#define DRM_AIGPU_DIGEST_SHA256 1U

#define DRM_AIGPU_ATTEST_OBJECTS 4U
#define DRM_AIGPU_INSTANCE_BYTES 16U
#define DRM_AIGPU_DIGEST_BYTES 32U
#define DRM_AIGPU_PUBLIC_BYTES 32U
#define DRM_AIGPU_NONCE_BYTES 32U
#define DRM_AIGPU_REPORT_BYTES 64U
#define DRM_AIGPU_SIGNED_BYTES 608U
#define DRM_AIGPU_SIGNATURE_BYTES 64U

/* Fixed at enrollment. The discovery response is informative. The
 * verifier must obtain its trust anchor over a separate trusted path. */
struct drm_aigpu_identity {
  __u32 provider;
  __u32 signature;
  __u32 digest;
  __u32 security_version;
  __u8 instance[DRM_AIGPU_INSTANCE_BYTES];
  __u8 public_key[DRM_AIGPU_PUBLIC_BYTES];
  __u8 manifest[DRM_AIGPU_DIGEST_BYTES];
};

struct drm_aigpu_attest_info {
  struct drm_aigpu_header header;
  /* output */
  struct drm_aigpu_identity identity;
  __aligned_u64 issued;
  __u32 reserved[2];
};

/* Each role is a nonzero application-defined label. Roles are strictly
 * increasing and handles are distinct. Versions refer to object data.
 * Objects must be sealed, resident and owned by this file's context. */
struct drm_aigpu_subject {
  __aligned_u64 handle;
  __aligned_u64 version;
  __u32 role;
  __u32 reserved;
};

struct drm_aigpu_challenge {
  __aligned_u64 context;
  __aligned_u64 revision;
  __u8 nonce[DRM_AIGPU_NONCE_BYTES];
  __u8 report_data[DRM_AIGPU_REPORT_BYTES];
  __u32 count;
  __u32 reserved;
  struct drm_aigpu_subject objects[DRM_AIGPU_ATTEST_OBJECTS];
};

/* The payload uses a fixed little-endian encoding independent of host
 * padding and byte order. The signature covers every payload byte. */
struct drm_aigpu_evidence {
  __u8 payload[DRM_AIGPU_SIGNED_BYTES];
  __u8 signature[DRM_AIGPU_SIGNATURE_BYTES];
};

struct drm_aigpu_attest {
  struct drm_aigpu_header header;
  struct drm_aigpu_challenge challenge;
  /* output */
  struct drm_aigpu_evidence evidence;
};

#define DRM_AIGPU_ATTEST_INFO 0x14
#define DRM_AIGPU_ATTEST 0x15

#define DRM_IOCTL_AIGPU_ATTEST_INFO \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_ATTEST_INFO, struct drm_aigpu_attest_info)
#define DRM_IOCTL_AIGPU_ATTEST \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_ATTEST, struct drm_aigpu_attest)

#endif
