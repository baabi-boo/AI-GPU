// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "check.h"
#include "guard/transfer.h"

namespace pair {

using namespace vortex::b2::hbm;

template <class Top>
void edge(Top& dut) {
  dut.clk = 1;
  dut.eval();
  dut.clk = 0;
  dut.eval();
}

template <class Top>
void reset(Top& dut) {
  dut.clk = 0;
  dut.reset = 1;
  dut.eval();
  edge(dut);
  dut.reset = 0;
}

inline bool bit(uint32_t value, uint32_t index) {
  return (value >> index) & 1;
}

template <class Top>
void clients(Top& dut, const std::vector<Client>& inputs) {
  dut.req_valid = 0;
  dut.rsp_ready = 0;
  for (size_t i = 0; i < inputs.size(); ++i) {
    if (inputs[i].ready) {
      dut.rsp_ready |= 1u << i;
    }
    if (inputs[i].access) {
      auto& request = *inputs[i].access;
      dut.req_valid |= 1u << i;
      dut.req_op[i] = static_cast<uint8_t>(request.kind);
      dut.req_beat[i] = request.address;
      dut.req_tag[i] = request.tag;
      dut.req_strobe[i] = request.strobe;
      check::write(dut.req_data[i], request.data);
    }
  }
}

template <class Top>
void client_result(const Top& dut, uint32_t index, const std::optional<Result>& result) {
  REQUIRE(bit(dut.rsp_valid, index) == result.has_value());
  if (result) {
    REQUIRE(dut.rsp_op[index] == static_cast<uint8_t>(result->kind));
    REQUIRE(dut.rsp_tag[index] == result->tag);
    REQUIRE(check::read<Beat>(dut.rsp_data[index]) == result->data);
    REQUIRE(bit(dut.rsp_corrected, index) == result->corrected);
    REQUIRE(bit(dut.rsp_error, index) == result->error);
  }
}

template <class Top>
void physical(Top& dut, const Sample& sample) {
  dut.phy_cmd_ready = 0;
  dut.phy_cpl_valid = 0;
  dut.phy_cpl_error = 0;
  for (uint32_t c = 0; c < 2; ++c) {
    const auto& input = sample.channels.at(c).input;
    if (input.ready) {
      dut.phy_cmd_ready |= 1u << c;
    }
    if (input.completion) {
      auto& record = *input.completion;
      dut.phy_cpl_valid |= 1u << c;
      dut.phy_cpl_error |= unsigned(record.error) << c;
      dut.phy_cpl_token[c] = record.token;
      check::write(dut.phy_cpl_rcode[c], record.payload);
    }
  }
  dut.eval();
  for (uint32_t c = 0; c < 2; ++c) {
    const auto& signals = sample.channels[c];
    REQUIRE(bit(dut.refresh_overdue, c) == signals.overdue);
    REQUIRE(bit(dut.phy_protocol_fault, c) == signals.protocol_fault);
    REQUIRE(bit(dut.phy_cpl_ready, c));
    auto& cmd = signals.command;
    REQUIRE(bit(dut.phy_cmd_valid, c) == cmd.has_value());
    if (cmd) {
      REQUIRE(dut.phy_cmd_op[c] == static_cast<unsigned>(cmd->op));
      REQUIRE(dut.phy_cmd_token[c] == cmd->token);
      REQUIRE(dut.phy_cmd_bank[c] == cmd->location.bank);
      REQUIRE(dut.phy_cmd_col[c] == cmd->location.column);
      REQUIRE(dut.phy_cmd_row[c] == cmd->location.row);
      REQUIRE(check::read<Codeword>(dut.phy_cmd_wcode[c]) == cmd->payload);
    }
  }
}

void maintenance();

} // namespace pair
