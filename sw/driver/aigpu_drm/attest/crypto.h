/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_ATTEST_CRYPTO_H
#define AIGPU_ATTEST_CRYPTO_H

#include "format.h"
#include <aigpu/attest.h>
#include <openssl/evp.h>
#include <openssl/rand.h>

struct ag_object;

int ag_object_digest(const struct ag_object *object, __u8 digest[DRM_AIGPU_DIGEST_BYTES]);
int ag_expectation_valid(const struct ag_expectation *expected);
int ag_verify_policy(const struct ag_expectation *expected, const struct ag_claims *claims);

#endif
