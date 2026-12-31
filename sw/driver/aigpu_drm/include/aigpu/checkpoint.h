/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_CHECKPOINT_CLIENT_H
#define AIGPU_CHECKPOINT_CLIENT_H

#include "tier.h"
#include <uapi/drm/aigpu_checkpoint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Data and result storage must be disjoint. Outputs remain unchanged
 * on failure. The block can be validated without a device endpoint. */
int ag_pack_page(const void *page, size_t bytes, struct drm_aigpu_block *out);
int ag_check_block(const struct drm_aigpu_block *block);
int ag_unpack_page(const struct drm_aigpu_block *block, void *page, size_t bytes);

/* Read a complete page by object offset. The checked reply includes
 * the effective data version, object properties and cache metadata. */
int ag_export_page(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
                   struct drm_aigpu_page_image *out);

/* Like DOWNLOAD for a direct object, but neither faults nor refreshes
 * any access stamp. A rejected later response preserves the confirmed
 * prefix. Guard successive pages with the first returned version. */
int ag_inspect_bytes(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
                     void *data, size_t bytes, struct ag_progress *progress);

#ifdef __cplusplus
}
#endif
#endif
