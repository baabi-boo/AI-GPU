// SPDX-License-Identifier: Apache-2.0
#include "access.h"

#include <stdexcept>

namespace vortex::b2::hbm {

Ownership::Ownership(const Layout& layout, const GuardConfig& config)
    : layout_(layout)
    , config_(config)
    , slot_bits_(1) {
  if (!config.clients || config.clients > 64 || !config.depth || config.depth > 64
      || !config.client_bits || config.client_bits > 32) {
    throw std::invalid_argument("invalid HBM guard capacity");
  }
  while ((1u << slot_bits_) < config.depth) {
    ++slot_bits_;
  }
  auto width = layout.geometry().tag_bits;
  if (width < slot_bits_ + 2) {
    throw std::invalid_argument("native HBM tag cannot carry generation and phase");
  }
  epochs_ = (1u << (width - slot_bits_ - 1)) - 1;
  tag_limit_ = static_cast<uint32_t>((uint64_t{1} << config.client_bits) - 1);
}

uint32_t Ownership::encode(Identity id) const {
  if (id.slot >= config_.depth || id.generation > epochs_) {
    throw std::out_of_range("invalid guard transaction identity");
  }
  uint32_t phase = id.generation * 2 + id.write;
  return (phase << slot_bits_) | id.slot;
}

Identity Ownership::decode(uint32_t tag) const {
  auto phase = tag >> slot_bits_;
  if ((phase >> 1) > epochs_) {
    throw std::invalid_argument("guard transaction tag does not fit");
  }
  return {phase >> 1, (phase & 1) != 0, tag & ((1u << slot_bits_) - 1)};
}

void Ownership::validate(const Access& access) const {
  layout_.channel(access.address);
  if (access.tag > tag_limit_ || static_cast<uint8_t>(access.kind) > 3) {
    throw std::invalid_argument("guard client input does not fit");
  }
}

void Ownership::validate(const std::vector<Client>& clients) const {
  if (clients.size() != config_.clients) {
    throw std::invalid_argument("missing guard client inputs");
  }
  for (const auto& client : clients) {
    if (client.access) {
      validate(*client.access);
    }
  }
}

Beat merge(const Beat& original, const Beat& replacement, uint64_t strobe) {
  Beat result = original;
  for (size_t i = 0; i < result.size(); ++i) {
    if ((strobe >> i) & 1) {
      result[i] = replacement[i];
    }
  }
  return result;
}

} // namespace vortex::b2::hbm
