// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"

namespace aigpu::ccl::capi {

transport::Limits limits(const aigpuCclLimits* value);
transport::Call parameters(const aigpuCclCall* value);
aigpuCclReport report(const transport::Report& source);

/// Validate an optional record before committing to a transaction.
/// The caller writes it only after the operation has succeeded.
template <typename T>
void optional_record(T* destination) {
  if (destination) {
    array(destination, 1);
  }
}

template <typename Function>
aigpuCclStatus connected(aigpuCclComm handle, Function operation) {
  return protect([&] {
    const auto comm = lookup<transport::Communicator>(handle);
    operation(comm);
  });
}

} // namespace aigpu::ccl::capi
