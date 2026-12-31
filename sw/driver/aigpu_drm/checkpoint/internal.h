/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_CHECKPOINT_INTERNAL_H
#define AIGPU_CHECKPOINT_INTERNAL_H

#include "../tier/internal.h"
#include <uapi/drm/aigpu_checkpoint.h>

int ag_encode_block(const __u8 *page, struct drm_aigpu_block *block);
int ag_image_command(struct ag_file *file, struct drm_aigpu_page_image *request);

#endif
