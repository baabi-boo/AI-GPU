// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native_plan.hpp"
#include "resources.hpp"

namespace aigpu::flash::native {

/// Own the runtime objects in dependency order. Per-launch resources
/// borrow the engine, and must be destroyed before a session is closed.
class Session {
public:
  Session() = default;
  Session(const Session&) = delete;
  Session& operator=(const Session&) = delete;

  ~Session() {
    close();
  }

  Outcome open(const char* path, uint32_t blocks) {
    if (!path || !*path || !blocks || context_.device) {
      return {Status::invalid_argument, Stage::validate};
    }
    if (blocks > UINT32_MAX / blas::wmma::warp_size) {
      return {Status::overflow, Stage::validate};
    }
    vx_result_t rc = vx_device_open(0, &context_.device);
    if (rc != VX_SUCCESS) {
      return runtime(rc, Stage::capability);
    }
    rc = vx_device_query(context_.device, VX_CAPS_GLOBAL_MEM_SIZE, &capacity_);
    if (rc != VX_SUCCESS) {
      return runtime(rc, Stage::capability);
    }
    vx_queue_info_t options{};
    options.struct_size = sizeof(options);
    options.priority = VX_QUEUE_PRIORITY_NORMAL;
    rc = vx_queue_create(context_.device, &options, &context_.queue);
    if (rc != VX_SUCCESS) {
      return runtime(rc, Stage::allocate);
    }
    rc = vx_module_load_file(context_.device, path, &context_.module);
    if (rc != VX_SUCCESS) {
      return runtime(rc, Stage::resolve);
    }
    return Engine::create(context_, blocks, true, engine_);
  }

  Outcome close() {
    resources_.clear();
    engine_ = Engine{};
    vx_result_t first = VX_SUCCESS;
    auto release = [&](vx_result_t result) {
      if (first == VX_SUCCESS) {
        first = result;
      }
    };
    if (context_.module) {
      release(vx_module_release(context_.module));
    }
    if (context_.queue) {
      release(vx_queue_release(context_.queue));
    }
    if (context_.device) {
      release(vx_device_release(context_.device));
    }
    context_ = {};
    capacity_ = 0;
    return runtime(first, Stage::none);
  }

  Engine& engine() {
    return engine_;
  }

  Resources& resources() {
    return resources_;
  }

  uint64_t capacity() const {
    return resources_.available(capacity_);
  }

private:
  blas::wmma::Context context_;
  Engine engine_;
  Resources resources_;
  uint64_t capacity_ = 0;

  static Outcome runtime(vx_result_t code, Stage stage) {
    return blas::wmma::detail::native(code, stage);
  }
};

/// All output arrays are staged on the device. The only write into
/// the caller's destination is the checked arena readback after all
/// launches, including optional reductions, have succeeded.
class Execution {
public:
  Outcome run(Session& session, const Request& request, Arguments args) {
    Status status = request.check(args);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    if (request.sizes.device_bytes > session.capacity()) {
      return {Status::insufficient_storage, Stage::allocate};
    }
    Engine& engine = session.engine();
    auto context = engine.context();
    const GeometryPlan& plan = request.geometry;
    Index index;
    status = index.bind(plan, args.pages);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Outcome outcome = Arena::allocate(context, request.planes(), arena_);
    if (!outcome.success()) {
      return outcome;
    }
    outcome = index.upload(engine, metadata_);
    if (!outcome.success()) {
      return outcome;
    }
    if (plan.partitions > 1) {
      outcome = Workspace::allocate(engine, plan.grid, false, false, plan.partitions, workspace_);
      if (!outcome.success()) {
        return outcome;
      }
    }
    if (arena_.bytes() != request.sizes.arena_bytes
        || metadata_.bytes() != request.sizes.metadata_bytes
        || workspace_.bytes() != request.sizes.workspace_bytes) {
      return {Status::incomplete, Stage::allocate};
    }
    Tensor views[4];
    for (size_t i = 0; i < 4; ++i) {
      status = arena_.view(i, views[i], i == 3 ? Access::writable : Access::input);
      if (status != Status::ok) {
        return {status, Stage::address};
      }
      if (i != 3) {
        outcome = arena_.encode(context, i, request.input(args, i));
        if (!outcome.success()) {
          return outcome;
        }
      }
    }
    Rules rules = plan.rules(metadata_);
    Device runner(engine);
    Report report;
    if (plan.paged()) {
      paged::Source source{rules, metadata_.table(), views[0], {views[1], views[2]}};
      paged::PagedAttention operation{source, views[3], {}};
      report = forward(runner, operation, workspace_.split());
    } else {
      Attention operation{{rules, views[0], views[1], views[2]}, views[3], {}};
      report = forward(runner, operation, workspace_.split());
    }
    if (!report.success()) {
      if (!runner.last().success()) {
        return runner.last();
      }
      return {report.status, report.step == Step::combine ? Stage::reduce : Stage::multiply};
    }
    if (report.metrics.elements != request.sizes.y_elements) {
      return {Status::incomplete, Stage::publish};
    }
    return arena_.decode(context, 3, request.output(args));
  }

private:
  Arena arena_;
  paged::Metadata metadata_;
  Workspace workspace_;
};

} // namespace aigpu::flash::native
