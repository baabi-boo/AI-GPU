// SPDX-License-Identifier: Apache-2.0
#include "transfer.h"

#include <stdexcept>

namespace vortex::b2::tmem {

void Transfer::validate() const {
  for (const auto& position : target) {
    if (position.bank >= kBanks || position.word >= kDepth) {
      throw std::out_of_range("tensor memory lane destination outside bank array");
    }
  }
}

void BankTargets::validate() const {
  for (auto address : addresses) {
    if (address >= kDepth) {
      throw std::out_of_range("tensor memory destination outside bank depth");
    }
  }
}

Transfer read_cells(const Cells& cells, Swizzle mode, uint8_t valid) {
  Transfer request;
  request.valid = valid;
  for (size_t lane = 0; lane < kLanes; ++lane) {
    if (request.active(lane)) {
      request.target[lane] = locate(cells[lane], mode);
    }
  }
  return request;
}

Transfer write_cells(const Cells& cells, Swizzle mode, uint8_t valid,
                     const CellData& data, const ByteMasks& enable) {
  auto request = read_cells(cells, mode, valid);
  for (size_t lane = 0; lane < kLanes; ++lane) {
    if (request.active(lane)) {
      bool upper = request.target[lane].upper;
      request.data[lane] = align_cell(data[lane], upper);
      request.enable[lane] = align_enable(enable[lane], upper);
    }
  }
  return request;
}

CellData collect_cells(const Transfer& request, const Returns& response) {
  if (response.valid & ~request.valid) {
    throw std::invalid_argument("unexpected tensor memory response lane");
  }
  auto available = response.valid & ~response.failed;
  CellData data{};
  for (size_t lane = 0; lane < kLanes; ++lane) {
    if (available & (1u << lane)) {
      data[lane] = extract_cell(response.data[lane], request.target[lane].upper);
    }
  }
  return data;
}

} // namespace vortex::b2::tmem
