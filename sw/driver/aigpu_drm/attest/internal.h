/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_ATTEST_INTERNAL_H
#define AIGPU_ATTEST_INTERNAL_H

#include "../memory/memory.h"
#include "format.h"

/* Only the software PCI harness can install a provider. Calls run with
 * the device lock held. A provider must not reenter the driver. */
struct ag_attester {
  struct drm_aigpu_identity identity;
  __u64 issued;
  int (*measure)(const struct ag_object *object, __u8 digest[DRM_AIGPU_DIGEST_BYTES]);
  int (*sign)(struct ag_attester *provider, struct drm_aigpu_evidence *evidence);
  void (*destroy)(struct ag_attester *provider);
};

int ag_attestation_check(const struct ag_device *device);
int ag_attestation_info(struct ag_file *file, struct drm_aigpu_attest_info *request);
int ag_attestation_quote(struct ag_file *file, struct drm_aigpu_attest *request);

#endif
