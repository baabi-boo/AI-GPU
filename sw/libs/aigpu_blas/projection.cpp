// SPDX-License-Identifier: Apache-2.0
#include "resident_io.hpp"

#include <algorithm>
#include <cstring>

namespace aigpu::blas::wmma {
namespace {

using kernels::Matrix;
using kernels::Region;
using kernels::Span;

struct Range {
  size_t offset = 0;
  size_t count = 0;

  Status reserve(size_t cells, size_t& total) {
    if (cells > PTRDIFF_MAX / 4 || total > PTRDIFF_MAX / 4 - cells) {
      return Status::overflow;
    }
    offset = total;
    count = cells;
    total += cells;
    return Status::ok;
  }

  Buffer bind(Buffer arena) const {
    if (!count) {
      return {};
    }
    return {arena.address + offset * 4, count * 4};
  }
};

template <typename T>
bool absent(Matrix<T> matrix) {
  return !matrix.storage.data && !matrix.storage.size && !matrix.rows && !matrix.cols && !matrix.stride;
}

template <typename T>
Status check_shape(Matrix<T> matrix, Problem problem) {
  if (matrix.rows != problem.rows || matrix.cols != problem.cols) {
    return Status::invalid_shape;
  }
  return matrix.check();
}

struct Staging {
  Problem problem;
  Region host;
  Range output;
  Range residual;
  Range bias;

  Status describe(Context context, const Projection& request, size_t& input_cells,
                  size_t& output_cells) {
    if (!request.left || !request.right || !request.left->valid() || !request.right->valid()
        || request.left->device() != context.device || request.right->device() != context.device) {
      return Status::invalid_argument;
    }
    float scale;
    Status status = combine(request.left->info(), request.right->info(), problem, scale);
    if (status != Status::ok) {
      return status;
    }
    status = request.transform.check(problem.integer());
    if (status != Status::ok) {
      return status;
    }
    Geometry geometry;
    status = Geometry::compute(problem, geometry);
    if (status != Status::ok) {
      return status;
    }
    Work work;
    status = Work::plan(geometry, request.tiling, work);
    if (status != Status::ok) {
      return status;
    }
    if (problem.integer()) {
      if (!absent(request.values)) {
        return Status::invalid_argument;
      }
      status = check_shape(request.integers, problem);
    } else {
      if (!absent(request.integers)) {
        return Status::invalid_argument;
      }
      status = check_shape(request.values, problem);
    }
    if (status != Status::ok) {
      return status;
    }
    host = problem.integer() ? request.integers.region() : request.values.region();
    size_t cells = static_cast<size_t>(problem.rows) * problem.cols;
    status = output.reserve(cells, output_cells);
    if (status != Status::ok) {
      return status;
    }
    if (request.transform.beta != 0) {
      status = check_shape(request.residual, problem);
      if (status != Status::ok) {
        return status;
      }
      status = residual.reserve(cells, input_cells);
      if (status != Status::ok) {
        return status;
      }
    } else if (!absent(request.residual)) {
      return Status::invalid_argument;
    }
    if (request.bias.size || request.bias.data) {
      if (problem.integer()) {
        return Status::unsupported;
      }
      status = request.bias.check(problem.cols);
      if (status != Status::ok) {
        return status;
      }
      return bias.reserve(problem.cols, input_cells);
    }
    return Status::ok;
  }

  Status stage(const Projection& request, Span<float> inputs) const {
    if (residual.count) {
      for (size_t row = 0; row < problem.rows; ++row) {
        for (size_t col = 0; col < problem.cols; ++col) {
          float value = request.residual(row, col);
          if (!kernels::finite(value)) {
            return Status::nonfinite;
          }
          inputs[residual.offset + row * problem.cols + col] = value;
        }
      }
    }
    for (size_t col = 0; col < bias.count; ++col) {
      float value = request.bias[col];
      if (!kernels::finite(value)) {
        return Status::nonfinite;
      }
      inputs[bias.offset + col] = value;
    }
    return Status::ok;
  }

  Status bind(const Projection& request, Buffer inputs, Buffer results, Group& group) const {
    Destination destination;
    destination.result = output.bind(results);
    destination.residual = residual.bind(inputs);
    destination.bias = bias.bind(inputs);
    destination.leading = problem.cols;
    destination.residual_leading = residual.count ? problem.cols : 0;
    destination.transform = request.transform;
    return product(*request.left, *request.right, destination, request.tiling, group);
  }

  Status verify(Span<const uint32_t> results) const {
    if (!problem.integer()) {
      for (size_t i = 0; i < output.count; ++i) {
        float value;
        std::memcpy(&value, &results[output.offset + i], sizeof(value));
        if (!kernels::finite(value)) {
          return Status::nonfinite;
        }
      }
    }
    return Status::ok;
  }

  void publish(const Projection& request, Span<const uint32_t> results) const {
    for (size_t row = 0; row < problem.rows; ++row) {
      for (size_t col = 0; col < problem.cols; ++col) {
        uint32_t raw = results[output.offset + row * problem.cols + col];
        if (problem.integer()) {
          std::memcpy(&request.integers(row, col), &raw, sizeof(raw));
        } else {
          std::memcpy(&request.values(row, col), &raw, sizeof(raw));
        }
      }
    }
  }
};

Status disjoint(const std::vector<Staging>& layout, Region descriptors) {
  std::vector<Region> outputs;
  outputs.reserve(layout.size());
  for (const Staging& group : layout) {
    if (group.host.overlaps(descriptors)) {
      return Status::overlap;
    }
    outputs.push_back(group.host);
  }
  std::sort(outputs.begin(), outputs.end(), [](Region a, Region b) { return a.start < b.start; });
  for (size_t i = 1; i < outputs.size(); ++i) {
    if (outputs[i - 1].overlaps(outputs[i])) {
      return Status::overlap;
    }
  }
  return Status::ok;
}

Outcome execute(Context context, Span<const Projection> requests, uint32_t max_blocks,
                const std::vector<Staging>& layout, const std::vector<float>& inputs,
                std::vector<uint32_t>& results) {
  detail::Allocation source;
  detail::Allocation output;
  Outcome outcome = output.allocate(context, results.size() * sizeof(uint32_t));
  if (!outcome.success()) {
    return outcome;
  }
  if (!inputs.empty()) {
    outcome = source.allocate(context, inputs.size() * sizeof(float));
    if (!outcome.success()) {
      return outcome;
    }
    outcome = source.write(context, 0, inputs.data(), inputs.size() * sizeof(float), Stage::upload);
    if (!outcome.success()) {
      return outcome;
    }
  }
  std::vector<Group> groups(requests.size);
  for (size_t i = 0; i < requests.size; ++i) {
    Status status = layout[i].bind(requests[i], source.buffer(), output.buffer(), groups[i]);
    if (status != Status::ok) {
      return {status, Stage::validate, VX_SUCCESS, static_cast<uint32_t>(i)};
    }
  }
  Plan plan;
  Status status = Plan::build({groups.data(), groups.size()}, plan);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  Prepared prepared;
  outcome = Prepared::prepare(context, plan, max_blocks, prepared);
  if (!outcome.success()) {
    return outcome;
  }
  outcome = prepared.execute(context);
  if (!outcome.success()) {
    return outcome;
  }
  return output.read(context, 0, results.data(), results.size() * sizeof(uint32_t), Stage::read_results);
}

} // namespace

Outcome project(Context context, Span<const Projection> requests, uint32_t max_blocks) {
  if (requests.size == 0 || max_blocks == 0) {
    return {Status::invalid_shape, Stage::validate};
  }
  if (requests.size > UINT32_MAX) {
    return {Status::overflow, Stage::validate};
  }
  Status status = requests.check(requests.size);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  Outcome outcome = detail::capabilities(context);
  if (!outcome.success()) {
    return outcome;
  }
  size_t input_cells = 0;
  size_t output_cells = 0;
  std::vector<Staging> layout(requests.size);
  for (size_t i = 0; i < requests.size; ++i) {
    status = layout[i].describe(context, requests[i], input_cells, output_cells);
    if (status != Status::ok) {
      return {status, Stage::validate, VX_SUCCESS, static_cast<uint32_t>(i)};
    }
  }
  status = disjoint(layout, requests.region(requests.size));
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  std::vector<float> inputs(input_cells);
  for (size_t i = 0; i < requests.size; ++i) {
    status = layout[i].stage(requests[i], {inputs.data(), inputs.size()});
    if (status != Status::ok) {
      return {status, Stage::validate, VX_SUCCESS, static_cast<uint32_t>(i)};
    }
  }
  std::vector<uint32_t> results(output_cells);
  outcome = execute(context, requests, max_blocks, layout, inputs, results);
  if (!outcome.success()) {
    return outcome;
  }
  Span<const uint32_t> readback{results.data(), results.size()};
  for (size_t i = 0; i < requests.size; ++i) {
    status = layout[i].verify(readback);
    if (status != Status::ok) {
      return {status, Stage::publish, VX_SUCCESS, static_cast<uint32_t>(i)};
    }
  }
  for (size_t i = 0; i < requests.size; ++i) {
    layout[i].publish(requests[i], readback);
  }
  return {};
}

} // namespace aigpu::blas::wmma
