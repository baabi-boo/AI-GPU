/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_BATCH_INTERNAL_H
#define AIGPU_BATCH_INTERNAL_H

#include <aigpu/queue.h>

int ag_batch_validate(const struct ag_batch *batch);
int ag_append_packet(struct ag_batch *batch, const struct ag_instruction *instruction);

#endif
