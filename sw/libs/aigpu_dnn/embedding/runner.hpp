// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "gradient.hpp"
#include "../../aigpu_blas/engine.hpp"

namespace aigpu::dnn::embedding {

using blas::device::Invocation;
using blas::device::Stage;

inline Invocation invocation(const Renormalize& operation) {
  return {"aigpu_emb_renorm", operation.tasks(), Stage::reduce};
}

inline Invocation invocation(const Gather& operation) {
  return {"aigpu_emb_gather", operation.tasks(), Stage::reduce};
}

inline Invocation invocation(const TableGradient& operation) {
  return {"aigpu_emb_table_gradient", operation.tasks(), Stage::reduce};
}

inline Invocation invocation(const SampleGradient& operation) {
  return {"aigpu_emb_sample_gradient", operation.tasks(), Stage::multiply};
}

} // namespace aigpu::dnn::embedding
