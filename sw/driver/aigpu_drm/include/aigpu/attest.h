/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_MOCK_ATTEST_H
#define AIGPU_MOCK_ATTEST_H

#include <aigpu/claims.h>
#include <aigpu/control.h>
#include <uapi/drm/aigpu_memory.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Enrollment creates a fresh, transient software signing key. The mock
 * owns the key until destruction. No key material is imported or saved.
 * Call before opening the device's first file. Retain the public identity
 * independently of the transport used to acquire subsequent evidence. */
int ag_mock_attest_enable(struct ag_mock_device *device, __u32 security_version,
                          const void *manifest, size_t bytes, struct drm_aigpu_identity *identity);

/// Discovery is unauthenticated. Never enroll from its output.
int ag_attest_discover(const struct ag_endpoint *endpoint, struct drm_aigpu_attest_info *out);

/// Generate evidence for a context on this file. Does not verify it.
int ag_attest_collect(const struct ag_endpoint *endpoint, const struct drm_aigpu_challenge *challenge,
                      struct drm_aigpu_evidence *out);

/// Compute the SHA-256 measurement of caller bytes followed by zeros
/// to the next page boundary. Set padded_bytes to bytes for no padding.
int ag_attest_measure(const void *data, size_t bytes, size_t padded_bytes,
                      __u8 digest[DRM_AIGPU_DIGEST_BYTES]);

#define AG_ATTEST_PRIVATE_SLICE (1U << 0)
#define AG_ATTEST_SOLE_CONTEXT (1U << 1)
#define AG_ATTEST_NONADMIN (1U << 2)
#define AG_ATTEST_UNRESET (1U << 3)

/* Exact binding to the expected principal, slice, layout and objects.
 * Minimum resource masks are subsets, sizes are lower bounds. A zero
 * count requests context evidence only. Zero all unused entries. */
struct ag_expectation {
  __u64 context;
  __u64 revision;
  __u32 uid;
  __u32 slice;
  __u32 requirements;
  __u32 count;
  struct drm_aigpu_reservation minimum;
  __u8 report_data[DRM_AIGPU_REPORT_BYTES];
  struct ag_measurement objects[DRM_AIGPU_ATTEST_OBJECTS];
};

/// Stateless interfaces require a fresh verifier-generated nonce and
/// application-managed expiration and single use.
int ag_attest_challenge(const struct ag_expectation *expected,
                        const __u8 nonce[DRM_AIGPU_NONCE_BYTES],
                        struct drm_aigpu_challenge *out);
int ag_attest_verify(const struct drm_aigpu_identity *trusted, const struct ag_expectation *expected,
                     const __u8 nonce[DRM_AIGPU_NONCE_BYTES],
                     const struct drm_aigpu_evidence *evidence, struct ag_claims *out);

/// Thread-safe, bounded challenge management. The verifier pins one
/// enrolled identity. Issue and finish may be out of order. Success
/// consumes a ticket once. A rejected report leaves its ticket pending.
struct ag_verifier;

#define AG_ATTEST_MAX_PENDING 256U
#define AG_ATTEST_MAX_LIFETIME_NS (300ULL * 1000000000ULL)

struct ag_verifier_options {
  __u64 lifetime_ns;
  __u32 capacity;
  __u32 reserved;
};

struct ag_pending {
  __u64 ticket;
  __u64 expires_ns; /* CLOCK_MONOTONIC */
  struct drm_aigpu_challenge challenge;
};

struct ag_verifier_stats {
  __u64 issued;
  __u64 accepted;
  __u64 rejected;
  __u64 expired;
  __u64 canceled;
  __u64 highest_sequence;
  __u32 pending;
  __u32 peak_pending;
};

int ag_verifier_new(const struct drm_aigpu_identity *trusted, struct ag_verifier_options options,
                    struct ag_verifier **out);
int ag_verifier_issue(struct ag_verifier *verifier, const struct ag_expectation *expected,
                      struct ag_pending *out);
int ag_verifier_finish(struct ag_verifier *verifier, __u64 ticket,
                       const struct drm_aigpu_evidence *evidence, struct ag_claims *out);
int ag_verifier_cancel(struct ag_verifier *verifier, __u64 ticket);
int ag_verifier_snapshot(struct ag_verifier *verifier, struct ag_verifier_stats *out);

/// Quiesce all callers before destroying the verifier.
void ag_verifier_destroy(struct ag_verifier *verifier);

#ifdef __cplusplus
}
#endif
#endif
