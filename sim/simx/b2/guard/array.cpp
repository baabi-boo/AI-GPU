// SPDX-License-Identifier: Apache-2.0
#include "array.h"

namespace vortex::b2::hbm {

void Guarded::reset() {
  guard_.reset();
  controller_.reset();
}

std::optional<uint32_t> Guarded::advance(const std::vector<Client>& clients,
                                        const std::vector<Feedback>& channels) {
  // Reject unrepresentable inputs before allowing either state change.
  guard_.ownership().validate(clients);
  auto& request = guard_.request();
  auto response = controller_.response();
  bool issued = controller_.advance(request ? &*request : nullptr, true, channels);
  return guard_.advance(clients, issued, response ? &*response : nullptr);
}

} // namespace vortex::b2::hbm
