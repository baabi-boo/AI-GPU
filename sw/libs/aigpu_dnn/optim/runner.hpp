// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "update.hpp"
#include "../runner.hpp"

namespace aigpu::dnn::optim {

inline Invocation invocation(const Scan& operation) {
  return {"aigpu_opt_scan", tiles(operation.rules), Stage::reduce};
}

inline Invocation invocation(const Reduce&) {
  return {"aigpu_opt_reduce", 1, Stage::reduce};
}

inline Invocation invocation(const Update& operation) {
  return {"aigpu_opt_update", operation.next.fields[0].chunks(), Stage::multiply};
}

} // namespace aigpu::dnn::optim
