// SPDX-License-Identifier: Apache-2.0
#include "crypto.h"
#include "../memory/memory.h"

static EVP_MD_CTX *ag_digest_begin(void) {
  EVP_MD_CTX *ctx = EVP_MD_CTX_new();

  if (!ctx) {
    return NULL;
  }
  if (EVP_DigestInit_ex2(ctx, EVP_sha256(), NULL) != 1) {
    EVP_MD_CTX_free(ctx);
    return NULL;
  }
  return ctx;
}

static int ag_digest_finish(EVP_MD_CTX *ctx, __u8 digest[DRM_AIGPU_DIGEST_BYTES]) {
  __u8 result[EVP_MAX_MD_SIZE];
  unsigned int bytes = 0;

  if (EVP_DigestFinal_ex(ctx, result, &bytes) != 1 || bytes != DRM_AIGPU_DIGEST_BYTES) {
    return -EIO;
  }
  memcpy(digest, result, DRM_AIGPU_DIGEST_BYTES);
  return 0;
}

int ag_attest_measure(const void *data, size_t bytes, size_t padded_bytes,
                      __u8 digest[DRM_AIGPU_DIGEST_BYTES]) {
  static const __u8 zeros[DRM_AIGPU_PAGE_BYTES];
  EVP_MD_CTX *ctx;
  size_t tail;
  int rc;

  if (!data || !bytes || !digest || bytes > PTRDIFF_MAX || padded_bytes < bytes) {
    return -EINVAL;
  }
  tail = padded_bytes - bytes;
  if (tail >= DRM_AIGPU_PAGE_BYTES || (tail && padded_bytes % DRM_AIGPU_PAGE_BYTES)) {
    return -EINVAL;
  }
  ctx = ag_digest_begin();
  if (!ctx) {
    return -EIO;
  }
  if (EVP_DigestUpdate(ctx, data, bytes) != 1
      || (tail && EVP_DigestUpdate(ctx, zeros, tail) != 1)) {
    rc = -EIO;
  } else {
    rc = ag_digest_finish(ctx, digest);
  }
  EVP_MD_CTX_free(ctx);
  return rc;
}

// Reading a sealed managed object must not change placement or page
// marks. Demand-zero holes do not represent committed, measured bytes.
int ag_object_digest(const struct ag_object *object, __u8 digest[DRM_AIGPU_DIGEST_BYTES]) {
  EVP_MD_CTX *ctx;
  size_t index;
  int rc = 0;

  if (object->bytes > PTRDIFF_MAX || !ag_page_aligned(object->bytes)) {
    return -EOVERFLOW;
  }
  if (!object->pages) {
    return ag_attest_measure(object->storage.data, object->bytes, object->bytes, digest);
  }
  ctx = ag_digest_begin();
  if (!ctx) {
    return -EIO;
  }
  for (index = 0; index < object->bytes / DRM_AIGPU_PAGE_BYTES; ++index) {
    const struct ag_page *page = &object->pages[index];

    if (!page->domain || !page->storage.data) {
      rc = -ENODATA;
      break;
    }
    if (EVP_DigestUpdate(ctx, page->storage.data, DRM_AIGPU_PAGE_BYTES) != 1) {
      rc = -EIO;
      break;
    }
  }
  if (!rc) {
    rc = ag_digest_finish(ctx, digest);
  }
  EVP_MD_CTX_free(ctx);
  return rc;
}
