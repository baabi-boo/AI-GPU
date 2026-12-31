// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/operators/bridge.hpp"
#include "check.hpp"
#include "vx_fixture.hpp"

#include <algorithm>
#include <array>
#include <cmath>

namespace {

namespace op = aigpu::blas::operators;
using op::Status;

void check_plan() {
  op::Plan plan;
  REQUIRE(plan.check({}) == Status::invalid_argument);
  REQUIRE(!plan.sizes().device_bytes && !plan.records() && !plan.shapes().size);
  REQUIRE(!plan.has(SIZE_MAX) && plan.slot(SIZE_MAX) == SIZE_MAX);
  REQUIRE(!plan.elements(op::plane_count));
  REQUIRE(op::derivative(UINT32_MAX) == op::plane_count);
  REQUIRE(!op::bit(AIGPU_ARG_COUNT));

  aigpu_op_shape shape{};
  shape.operation = AIGPU_OP_LINEAR;
  shape.rows = 3;
  shape.cols = 5;
  shape.depth = 7;
  shape.rank = 2;
  shape.adapter = .25f;
  shape.alpha = 1;
  shape.optional = op::column_parameters | op::row_parameters;
  shape.gradients = op::bit(AIGPU_ARG_X) | op::bit(AIGPU_ARG_GAIN) | op::bit(AIGPU_ARG_ROW_GAIN);
  REQUIRE(op::Plan::build(shape, plan) == Status::ok);
  auto dimensions = plan.sizes();
  REQUIRE(dimensions.elements[AIGPU_ARG_X] == 21);
  REQUIRE(dimensions.elements[AIGPU_ARG_WEIGHT] == 35);
  REQUIRE(dimensions.elements[AIGPU_ARG_DOWN] == 14);
  REQUIRE(dimensions.elements[AIGPU_ARG_UP] == 10);
  REQUIRE(dimensions.result_elements == 15);
  REQUIRE(plan.elements(op::d_column) == 5);
  REQUIRE(plan.elements(op::d_row) == 3);
  REQUIRE(plan.elements(op::saved) == 15);
  REQUIRE(plan.elements(op::projected) == 6 && plan.elements(op::d_projected) == 6);
  REQUIRE(plan.elements(op::d_product) == 15 && plan.elements(op::d_preactivation) == 15);
  REQUIRE(!plan.elements(op::derivative(AIGPU_ARG_BIAS)) && !plan.elements(op::d_affine));
  std::array<bool, op::plane_count> visited{};
  for (size_t i = 0; i < op::plane_count; ++i) {
    if (plan.has(i)) {
      auto slot = plan.slot(i);
      REQUIRE(slot < plan.shapes().size && !visited[slot]);
      visited[slot] = true;
      auto tensor = plan.shapes()[slot];
      REQUIRE(tensor.rows * tensor.cols == plan.elements(i));
    } else {
      REQUIRE(plan.slot(i) == SIZE_MAX);
    }
  }
  REQUIRE(std::count(visited.begin(), visited.end(), true) == static_cast<long>(plan.shapes().size));
  shape.cols = 0;
  REQUIRE(op::Plan::build(shape, plan) == Status::invalid_shape);
  REQUIRE(plan.sizes().device_bytes == dimensions.device_bytes);
  shape.rows = UINT32_MAX;
  shape.cols = UINT32_MAX;
  REQUIRE(op::Plan::build(shape, plan) == Status::overflow);
  REQUIRE(plan.sizes().device_bytes == dimensions.device_bytes);
}

void pointwise(op::Engine& engine) {
  aigpu_op_shape shape{};
  shape.operation = AIGPU_OP_POINTWISE;
  shape.rows = 1;
  shape.cols = 3;
  shape.activation = AIGPU_ACT_RELU;
  shape.optional = op::bit(AIGPU_ARG_GAIN);
  shape.gradients = shape.optional;
  shape.alpha = .5f;
  op::Plan plan;
  REQUIRE(op::Plan::build(shape, plan) == Status::ok);
  REQUIRE(plan.elements(op::d_product) == 3);
  REQUIRE(plan.elements(op::d_column) == 3);
  REQUIRE(!plan.has(op::derivative(AIGPU_ARG_X)));
  REQUIRE(!plan.has(op::derivative(AIGPU_ARG_BIAS)));
  REQUIRE(!plan.has(op::saved));
  float x[] = {-2, 4, 6};
  float gain[] = {-1, 2, 0};
  float grad[] = {7, -2, 3};
  float y[] = {4, 5, 6};
  float dg[] = {1, 2, 3};
  op::Binding bound;
  bound.arrays.inputs[AIGPU_ARG_X] = x;
  bound.arrays.inputs[AIGPU_ARG_GAIN] = gain;
  bound.arrays.upstream = grad;
  bound.arrays.result = y;
  bound.arrays.derivatives[AIGPU_ARG_GAIN] = dg;
  auto capacity = plan.sizes().device_bytes;
  REQUIRE(plan.check(bound) == Status::ok);
  REQUIRE(op::run(engine, capacity - 1, plan, bound).status == Status::insufficient_storage);
  REQUIRE(y[0] == 4 && dg[1] == 2 && engine.resolved() == 0);
  auto bad = bound;
  bad.arrays.result = dg + 1;
  REQUIRE(op::run(engine, capacity, plan, bad).status == Status::overlap);
  REQUIRE(engine.resolved() == 0);
  REQUIRE(op::host(plan, bound, 2).success());
  REQUIRE(y[0] == 1 && y[1] == 4 && !y[2]);
  REQUIRE(dg[0] == -7 && dg[1] == -4 && !dg[2]);
  std::fill_n(y, 3, -1);
  std::fill_n(dg, 3, -1);
  REQUIRE(op::run(engine, capacity, plan, bound).success());
  REQUIRE(y[0] == 1 && y[1] == 4 && !y[2]);
  REQUIRE(dg[0] == -7 && dg[1] == -4 && !dg[2]);
  REQUIRE(engine.resolved() == 3);
}

} // namespace

int main() {
  check_plan();
  fixture::Device device;
  op::Engine engine;
  REQUIRE(op::Engine::create({device.device, device.queue, device.module}, 2, false, engine).success());
  pointwise(engine);
  return check::done("operator planning, selected parameter gradients and RV64 publication");
}
