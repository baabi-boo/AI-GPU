// SPDX-License-Identifier: Apache-2.0
#include "crypto.h"

/* Verification uses the pre-enrolled public key. No field from the
 * payload is used to select an algorithm, provider or key. */
static int ag_verify_signature(const struct drm_aigpu_identity *trusted,
                               const struct drm_aigpu_evidence *evidence) {
  EVP_PKEY *key;
  EVP_MD_CTX *ctx;
  int rc = -EIO;

  key = EVP_PKEY_new_raw_public_key_ex(NULL, "ED25519", NULL,
                                       trusted->public_key, sizeof(trusted->public_key));
  if (!key) {
    return -EIO;
  }
  ctx = EVP_MD_CTX_new();
  if (!ctx) {
    rc = -ENOMEM;
  } else if (EVP_DigestVerifyInit(ctx, NULL, NULL, NULL, key) == 1) {
    int valid = EVP_DigestVerify(ctx, evidence->signature, sizeof(evidence->signature),
                                 evidence->payload, sizeof(evidence->payload));

    rc = valid == 1 ? 0 : (valid == 0 ? -EKEYREJECTED : -EIO);
  }
  EVP_MD_CTX_free(ctx);
  EVP_PKEY_free(key);
  return rc;
}

int ag_attest_verify(const struct drm_aigpu_identity *trusted, const struct ag_expectation *expected,
                     const __u8 nonce[DRM_AIGPU_NONCE_BYTES],
                     const struct drm_aigpu_evidence *evidence, struct ag_claims *out) {
  struct drm_aigpu_challenge challenge;
  struct drm_aigpu_evidence input;
  struct ag_claims claims;
  int rc;

  if (!evidence || !out) {
    return -EINVAL;
  }
  rc = ag_identity_valid(trusted);
  if (!rc) {
    rc = ag_attest_challenge(expected, nonce, &challenge);
  }
  if (rc) {
    return rc;
  }
  input = *evidence;
  rc = ag_verify_signature(trusted, &input);
  if (!rc) {
    rc = ag_decode_claims(input.payload, &claims);
  }
  if (!rc && memcmp(&claims.identity, trusted, sizeof(*trusted))) {
    rc = -EKEYREJECTED;
  }
  if (!rc) {
    rc = ag_claims_match(&claims, &challenge);
  }
  if (!rc) {
    rc = ag_verify_policy(expected, &claims);
  }
  if (!rc) {
    *out = claims;
  }
  return rc;
}
