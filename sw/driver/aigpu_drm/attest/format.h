/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_ATTEST_FORMAT_H
#define AIGPU_ATTEST_FORMAT_H

#include <aigpu/claims.h>
#include <uapi/drm/aigpu_memory.h>
#include <uapi/drm/aigpu_queue.h>
#ifdef __KERNEL__
#include <linux/errno.h>
#include <linux/string.h>
#else
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <string.h>
#endif

#define AG_ATTEST_FORMAT 1U

int ag_identity_valid(const struct drm_aigpu_identity *identity);
int ag_challenge_valid(const struct drm_aigpu_challenge *challenge);
int ag_measurement_valid(const struct ag_measurement *object);
int ag_claims_valid(const struct ag_claims *claims);
int ag_claims_match(const struct ag_claims *claims, const struct drm_aigpu_challenge *challenge);
int ag_encode_claims(const struct ag_claims *claims, __u8 payload[DRM_AIGPU_SIGNED_BYTES]);
int ag_decode_claims(const __u8 payload[DRM_AIGPU_SIGNED_BYTES], struct ag_claims *out);

#endif
