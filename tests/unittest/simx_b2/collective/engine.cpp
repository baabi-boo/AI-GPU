// SPDX-License-Identifier: Apache-2.0
#include "collective/check.h"
#include "VTree.h"

namespace collective_check {

namespace {

void drive(VTree& dut, const TreeInput& input) {
  const auto config = input.configure.value_or(TreeCommand{});
  dut.die_id = input.die;
  dut.cfg_valid = input.configure.has_value();
  dut.cfg_group_id = config.group;
  dut.cfg_coll_op = static_cast<unsigned>(config.op);
  dut.cfg_red_op = static_cast<unsigned>(config.reduction);
  dut.cfg_dtype = static_cast<unsigned>(config.type);
  dut.cfg_child_mask = config.children;
  dut.cfg_member_mask = config.members;
  dut.cfg_parent_coord = point(config.parent);
  dut.cfg_is_root = config.root;
  dut.cfg_scatter_slice = config.slice;
  dut.cfg_tree_depth = config.depth;
  dut.cfg_timeout_cycles = config.timeout;
  auto local = input.local.value_or(Contribution{});
  dut.local_contrib_valid = input.local.has_value();
  dut.local_contrib_group_id = local.group;
  check::write(dut.local_contrib_payload, local.payload);
  wires::drive(dut.in_flit, pack(input.network));
  dut.coll_out_ready = input.ready;
  dut.eval();
}

void compare(const VTree& dut, const Collectives& model) {
  REQUIRE(dut.in_ready);
  REQUIRE(dut.coll_out_valid == model.output().valid);
  verify(dut.coll_out_flit, 0, model.output().held);
  auto flags = model.flags();
  REQUIRE(dut.group_active_out == flags.active);
  REQUIRE(dut.group_done_pulse_out == flags.done);
  REQUIRE(dut.group_err_out == flags.error);
  REQUIRE(dut.group_timeout_out == flags.timeout);
  for (unsigned i = 0; i < collective_groups; ++i) {
    REQUIRE(field(dut.group_age_out, i, 16) == model.group(i).age);
  }
  auto& totals = model.counters();
  REQUIRE(dut.coll_ops_done_out == totals.operations);
  REQUIRE(dut.coll_flits_reduced_out == totals.arrivals);
  REQUIRE(dut.coll_barriers_done_out == totals.barriers);
  REQUIRE(dut.coll_timeouts_out == totals.timeouts);
  REQUIRE(dut.coll_nan_events_out == totals.nan);
  REQUIRE(dut.coll_ecc_errors_out == totals.ecc);
  for (unsigned i = 0; i < totals.histogram.size(); ++i) {
    REQUIRE(dut.coll_op_hist_out[i] == totals.histogram[i]);
  }
}

void step(VTree& dut, Collectives& model, const TreeInput& input) {
  drive(dut, input);
  check::edge(dut);
  model.advance(input);
  ++check::cycle;
  compare(dut, model);
}

void operands(VTree& dut, Collectives& model, check::Random& random) {
  TreeCommand spec;
  spec.root = true;
  spec.children = 2;
  spec.members = 14;
  for (unsigned type = 0; type < 8; ++type) {
    spec.type = static_cast<LaneType>(type);
    for (unsigned op = 0; op < 4; ++op) {
      spec.reduction = static_cast<Reduction>(op);
      for (unsigned rep = 0; rep < 256; ++rep) {
        spec.group = (type + rep) % 8;
        TreeInput input;
        input.configure = spec;
        step(dut, model, input);
        input.configure.reset();
        auto local = random.bytes<Block>();
        auto data = random.bytes<Block>();
        if (!(rep % 8)) {
          // Adjacent signs at the same exponent exercise cancellation
          // and renormalization more often than independent operands.
          for (size_t i = 1; i < data.size(); i += 2) {
            data[i] = local[i] ^ 128;
          }
        }
        input.local = Contribution{spec.group, local};
        step(dut, model, input);
        input.local.reset();
        Flit item;
        item.header.source = geometry.point(1);
        item.header.id = spec.group;
        item.header.form = Form::single;
        item.header.operation = static_cast<unsigned>(Operation::tensor_reduction);
        item.payload = data;
        input.network = encode(item).flit;
        step(dut, model, input);
        step(dut, model, {});
        REQUIRE(model.output().valid);
        REQUIRE(model.output().held->payload == reduce(spec.type, spec.reduction, local, data));
        step(dut, model, {});
      }
    }
  }
  REQUIRE(model.counters().operations == 8192);
}

} // namespace

void tree() {
  VTree dut;
  check::reset(dut);
  Collectives model(geometry);
  check::Random random(0x186507);
  operands(dut, model, random);
  uint32_t concurrent = 0;
  for (unsigned i = 0; i < 38000; ++i) {
    TreeInput input;
    input.die = coin(random);
    input.ready = coin(random);
    if (!(random.next() % 3)) {
      input.configure = command(random);
    }
    if (coin(random)) {
      auto group = static_cast<uint8_t>(random.next() % 8);
      input.local = Contribution{group, random.bytes<Block>()};
    }
    if (random.next() % 5) {
      input.network = coin(random) ? packet(random) : wires::flit(random);
      if (input.local && model.observes(input.network)
          && input.local->group == (input.network->header.id & 7)) {
        ++concurrent;
      }
    }
    step(dut, model, input);
  }
  auto& totals = model.counters();
  REQUIRE(totals.ecc && totals.nan && totals.timeouts && concurrent);
  for (auto count : totals.histogram) {
    REQUIRE(count > 10);
  }
  std::cout << "Tree " << totals.operations << " completions " << totals.barriers
            << " barriers " << totals.nan << " NaN events " << totals.ecc
            << " parity errors " << concurrent << " shared-group arrivals\n";
}

} // namespace collective_check
