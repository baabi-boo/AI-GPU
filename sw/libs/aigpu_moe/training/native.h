// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_MOE_EXPERTS_TRAIN_H
#define AIGPU_MOE_EXPERTS_TRAIN_H

#include "../experts/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_MOE_API __attribute__((visibility("default")))
#else
#define AIGPU_MOE_API
#endif

enum {
  AIGPU_MOE_D_INPUT = 1,
  AIGPU_MOE_D_LOGITS = 2,
  AIGPU_MOE_D_GATE = 4,
  AIGPU_MOE_D_UP = 8,
  AIGPU_MOE_D_DOWN = 16,
  AIGPU_MOE_D_GATE_BIAS = 32,
  AIGPU_MOE_D_UP_BIAS = 64,
  AIGPU_MOE_D_DOWN_BIAS = 128,
  AIGPU_MOE_D_RESIDUAL = 256
};

/* Select at least one leaf. Each bias requires its matrix gradient.
 * With tied=1 the residual and input pointers must be identical and
 * d_input includes both paths. Request d_input but omit d_residual.
 * The two optional mean penalties affect d_logits only. */
typedef struct aigpu_moe_training {
  uint32_t leaves;
  uint32_t tied;
  float balance;
  float z_loss;
} aigpu_moe_training;

/* Forward counts use the same shapes as inference. Its workspace includes
 * the training tape and all reverse scratch. Gradient bytes hold the
 * additional upstream and selected external outputs on the device. */
typedef struct aigpu_moe_training_sizes {
  aigpu_moe_sizes forward;
  uint64_t gradient_bytes;
  uint64_t device_bytes;
} aigpu_moe_training_sizes;

/* Upstream has the shape of y. Each requested destination must have
 * the shape of its corresponding forward input. Set all other fields
 * to NULL. Keep all writes disjoint from one another and all inputs. */
typedef struct aigpu_moe_derivatives {
  const float* upstream;
  float* d_input;
  float* d_logits;
  float* d_gate;
  float* d_up;
  float* d_down;
  float* d_gate_bias;
  float* d_up_bias;
  float* d_down_bias;
  float* d_residual;
} aigpu_moe_derivatives;

AIGPU_MOE_API int32_t aigpu_moe_train_requirements(const aigpu_moe_shape* shape,
                                                   const aigpu_moe_training* training,
                                                   aigpu_moe_training_sizes* sizes);

/* Recompute the complete FP32 forward and differentiate the frozen
 * dispatch. Forward outputs and all gradients publish on success only. */
AIGPU_MOE_API int32_t aigpu_moe_train(void* handle, const aigpu_moe_shape* shape,
                                      const aigpu_moe_arrays* arrays,
                                      const aigpu_moe_training* training,
                                      const aigpu_moe_derivatives* derivatives);

AIGPU_MOE_API int32_t aigpu_moe_train_host(const aigpu_moe_shape* shape,
                                           const aigpu_moe_arrays* arrays,
                                           const aigpu_moe_training* training,
                                           const aigpu_moe_derivatives* derivatives,
                                           uint32_t workers);

#undef AIGPU_MOE_API

#ifdef __cplusplus
}
#endif
#endif
