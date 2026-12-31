// SPDX-License-Identifier: Apache-2.0
#include "pool.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace {

std::vector<native::Scratch> workspace_slots(std::size_t count, const aigpuNativeScratch* slots) {
  check_array(slots, count, 1024);
  std::vector<native::Scratch> result;
  result.reserve(count);
  for (std::size_t i = 0; i < count; ++i) {
    const auto& item = slots[i];
    result.push_back({label(item.name), item.bytes, item.alignment});
  }
  return result;
}

std::vector<native::Stage> stage_list(std::size_t count, const aigpuNativeStage* stages) {
  check_array(stages, count, native::Batch::max_launches);
  std::vector<native::Stage> result;
  result.reserve(count);
  for (std::size_t i = 0; i < count; ++i) {
    const auto& item = stages[i];
    const auto& dispatch = item.dispatch;
    check_array(item.scratch, item.count, 1024);
    std::vector<native::ScratchArg> bindings;
    bindings.reserve(item.count);
    for (std::size_t j = 0; j < item.count; ++j) {
      const auto& arg = item.scratch[j];
      bindings.push_back({arg.slot, arg.offset, mode(arg.mode)});
    }
    auto kernel = get<native::Kernel>(dispatch.kernel);
    result.push_back({*kernel, geometry(dispatch.geometry), parameters(dispatch),
                      std::move(bindings)});
  }
  return result;
}

} // namespace

aigpuResult aigpuNativePipelineCreate(size_t slot_count, const aigpuNativeScratch* slots,
                                      size_t stage_count, const aigpuNativeStage* stages,
                                      aigpuNativePipeline* pipeline) {
  return create<native::Pipeline>(pipeline, [&] {
    auto requests = workspace_slots(slot_count, slots);
    return native::Pipeline(std::move(requests), stage_list(stage_count, stages));
  });
}

aigpuResult aigpuNativePipelineWorkspace(aigpuNativePipeline pipeline, aigpuNativeWorkspace* info) {
  return invoke([&] {
    const auto source = get<native::Pipeline>(pipeline);
    const auto value = source->workspace();
    output(info) = {source->size(), value.placements.size(), value.bytes, value.alignment,
                    value.sum_bytes, value.peak_live};
  });
}

aigpuResult aigpuNativePipelineSlot(aigpuNativePipeline pipeline, size_t slot,
                                    aigpuNativeScratchInfo* info) {
  return invoke([&] {
    const auto workspace = get<native::Pipeline>(pipeline)->workspace();
    const auto& value = at(workspace.placements, slot);
    aigpuNativeScratchInfo result{};
    fixed_text(result.name, value.slot.name);
    result.bytes = value.slot.bytes;
    result.alignment = value.slot.alignment;
    result.offset = value.offset;
    result.first_stage = value.first_stage;
    result.last_stage = value.last_stage;
    output(info) = result;
  });
}

aigpuResult aigpuNativePipelineBind(aigpuNativePipeline pipeline, aigpuNativeBuffer workspace,
                                    aigpuNativeBatch* batch) {
  return create<native::Batch>(batch, [&] {
    return get<native::Pipeline>(pipeline)->bind(*get<native::Buffer>(workspace));
  });
}

aigpuResult aigpuNativePipelineBindPool(aigpuNativePipeline pipeline, aigpuNativePool pool,
                                        aigpuNativeBatch* batch) {
  return create<native::Batch>(batch, [&] {
    return get<native::Pipeline>(pipeline)->bind(*get<native::PagePool>(pool));
  });
}

aigpuResult aigpuNativePipelinePoolCommand(aigpuNativeBridge bridge, aigpuNativePipeline pipeline,
                                           aigpuNativePool pool, aigpuCommand* result) {
  return command(result, [&] {
    return get<native::Bridge>(bridge)->pipeline(*get<native::Pipeline>(pipeline),
                                                 *get<native::PagePool>(pool));
  });
}
