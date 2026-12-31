// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"
#include "policy.hpp"
#include "../capi/graph.hpp"

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;
using aigpu::b2::Buffer;
using aigpu::b2::Command;
using aigpu::b2::Executable;
using aigpu::b2::Stream;

aigpuResult aigpuDrmBridgeCreate(aigpuStream stream, aigpuDrmLease lease, aigpuDrmBridge* bridge) {
  return driver::object<Bridge>(bridge, [&] {
    return Bridge(*get<Stream>(stream), *get<Lease>(lease));
  });
}

aigpuResult aigpuDrmBatchesCompile(aigpuDrmBatches batches, aigpuDrmBridge bridge,
                                  const aigpuDrmBudget* budget, aigpuGraphExec* graph) {
  return driver::object<Executable>(graph, [&] {
    return get<PageBatches>(batches)->compile(*get<Bridge>(bridge), driver::budget(budget));
  });
}

aigpuResult aigpuDrmCommandExecute(aigpuDrmBridge bridge, aigpuDrmProgram program,
                                  const aigpuDrmBudget* budget, aigpuCommand* command) {
  return driver::object<Command>(command, [&] {
    return get<Bridge>(bridge)->execute(*get<Program>(program), driver::budget(budget));
  });
}

aigpuResult aigpuDrmCommandUpload(aigpuDrmBridge bridge, aigpuDrmRegion destination,
                                 aigpuBuffer source, uint64_t guard, aigpuCommand* command) {
  return driver::object<Command>(command, [&] {
    return get<Bridge>(bridge)->upload(*get<Region>(destination), *get<Buffer>(source), guard);
  });
}

aigpuResult aigpuDrmCommandDownload(aigpuDrmBridge bridge, aigpuBuffer destination,
                                   aigpuDrmRegion source, uint64_t guard, aigpuCommand* command) {
  return driver::object<Command>(command, [&] {
    return get<Bridge>(bridge)->download(*get<Buffer>(destination), *get<Region>(source), guard);
  });
}

aigpuResult aigpuDrmCommandFill(aigpuDrmBridge bridge, aigpuDrmRegion destination,
                               const void* pattern, size_t width, uint64_t guard, uint32_t paged,
                               aigpuCommand* command) {
  return driver::object<Command>(command, [&] {
    auto owner = get<Bridge>(bridge);
    auto view = get<Region>(destination);
    if (flag(paged)) {
      return CacheBridge(*owner).fill(*view, pattern, width, guard);
    }
    return owner->fill(*view, pattern, width, guard);
  });
}

aigpuResult aigpuDrmCommandPrefetch(aigpuDrmBridge bridge, aigpuDrmRegion region,
                                   uint32_t domain, aigpuCommand* command) {
  return driver::object<Command>(command, [&] {
    return get<Bridge>(bridge)->prefetch(*get<Region>(region), driver::domain(domain));
  });
}

aigpuResult aigpuDrmCommandDiscard(aigpuDrmBridge bridge, aigpuDrmRegion region,
                                  uint64_t guard, aigpuCommand* command) {
  return driver::object<Command>(command, [&] {
    return get<Bridge>(bridge)->discard(*get<Region>(region), guard);
  });
}

aigpuResult aigpuDrmCommandAdvise(aigpuDrmBridge bridge, aigpuDrmRegion region,
                                 const drm_aigpu_advice* advice, uint64_t guard,
                                 aigpuCommand* command) {
  return driver::object<Command>(command, [&] {
    CacheBridge commands(*get<Bridge>(bridge));
    return commands.advise(*get<Region>(region), driver::advice(input(advice)), guard);
  });
}

aigpuResult aigpuDrmCommandEvict(aigpuDrmBridge bridge, aigpuDrmRegion region,
                                uint64_t guard, aigpuCommand* command) {
  return driver::object<Command>(command, [&] {
    return CacheBridge(*get<Bridge>(bridge)).evict(*get<Region>(region), guard);
  });
}

aigpuResult aigpuDrmCommandTrim(aigpuDrmBridge bridge, const drm_aigpu_pressure* pressure,
                               aigpuCommand* command) {
  return driver::object<Command>(command, [&] {
    return CacheBridge(*get<Bridge>(bridge)).trim(driver::pressure(input(pressure), false));
  });
}
