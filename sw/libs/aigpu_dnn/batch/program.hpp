// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "execution.hpp"

namespace aigpu::dnn::batch {

/// Optional passes use exactly the predicate checked by the launched
/// operation. Stop on the first failure, before any downstream pass
/// can read its incomplete scratch. Both backends follow this order.
template <typename... Algorithms, typename Backend, typename Model>
Outcome program(Backend& backend, const Frame<Model>& data) {
  static_assert(sizeof...(Algorithms) > 0);
  Outcome outcome;
  auto run = [&](auto algorithm) {
    using Algorithm = decltype(algorithm);
    if (outcome.success() && Algorithm::required(data.model)) {
      outcome = backend.run(Pass<Model, Algorithm>{data});
    }
  };
  (run(Algorithms{}), ...);
  return outcome;
}

} // namespace aigpu::dnn::batch
