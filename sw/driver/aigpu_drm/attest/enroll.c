// SPDX-License-Identifier: Apache-2.0
#include "crypto.h"
#include "internal.h"
#include "../mock/internal.h"

struct ag_mock_attester {
  struct ag_attester provider;
  EVP_PKEY *key;
};

static int ag_sign_report(struct ag_attester *provider, struct drm_aigpu_evidence *evidence) {
  struct ag_mock_attester *mock = (struct ag_mock_attester *)provider;
  EVP_MD_CTX *ctx = EVP_MD_CTX_new();
  size_t size = sizeof(evidence->signature);
  int rc = -EIO;

  if (!ctx) {
    return -ENOMEM;
  }
  if (EVP_DigestSignInit(ctx, NULL, NULL, NULL, mock->key) == 1
      && EVP_DigestSign(ctx, evidence->signature, &size,
                        evidence->payload, sizeof(evidence->payload)) == 1
      && size == sizeof(evidence->signature)) {
    rc = 0;
  }
  EVP_MD_CTX_free(ctx);
  return rc;
}

static void ag_end_enrollment(struct ag_attester *provider) {
  struct ag_mock_attester *mock = (struct ag_mock_attester *)provider;

  EVP_PKEY_free(mock->key);
  free(mock);
}

static int ag_generate(struct ag_mock_attester *mock, __u32 security_version,
                       const void *manifest, size_t bytes) {
  struct drm_aigpu_identity *identity = &mock->provider.identity;
  size_t size = sizeof(identity->public_key);
  int rc;

  identity->provider = DRM_AIGPU_PROVIDER_MOCK;
  identity->signature = DRM_AIGPU_SIGN_ED25519;
  identity->digest = DRM_AIGPU_DIGEST_SHA256;
  identity->security_version = security_version;
  rc = ag_attest_measure(manifest, bytes, bytes, identity->manifest);
  if (rc) {
    return rc;
  }
  mock->key = EVP_PKEY_Q_keygen(NULL, NULL, "ED25519");
  if (!mock->key || EVP_PKEY_get_raw_public_key(mock->key, identity->public_key, &size) != 1
      || size != sizeof(identity->public_key)
      || RAND_bytes(identity->instance, sizeof(identity->instance)) != 1
      || ag_identity_valid(identity)) {
    return -EIO;
  }
  mock->provider.sign = ag_sign_report;
  mock->provider.measure = ag_object_digest;
  mock->provider.destroy = ag_end_enrollment;
  return 0;
}

static int ag_publish_identity(struct ag_device *device, struct ag_attester *provider,
                               struct drm_aigpu_identity *identity) {
  if (device->removed) {
    return -ENODEV;
  }
  if (!(device->capabilities & DRM_AIGPU_CAP_MOCK)) {
    return -EOPNOTSUPP;
  }
  if (device->attester || device->opened) {
    return -EBUSY;
  }
  device->attester = provider;
  device->capabilities |= DRM_AIGPU_CAP_MOCK_ATTEST;
  *identity = provider->identity;
  return 0;
}

int ag_mock_attest_enable(struct ag_mock_device *device, __u32 security_version,
                          const void *manifest, size_t bytes, struct drm_aigpu_identity *identity) {
  struct ag_mock_attester *mock;
  int rc;

  if (!device || !security_version || !manifest || !bytes || !identity) {
    return -EINVAL;
  }
  mock = calloc(1, sizeof(*mock));
  if (!mock) {
    return -ENOMEM;
  }
  rc = ag_generate(mock, security_version, manifest, bytes);
  if (!rc) {
    pthread_mutex_lock(&device->lock);
    rc = ag_publish_identity(&device->core, &mock->provider, identity);
    pthread_mutex_unlock(&device->lock);
  }
  if (rc) {
    ag_end_enrollment(&mock->provider);
  }
  return rc;
}
