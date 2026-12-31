// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"

namespace aigpu::b2::capi::driver {

// Reject unused fields to catch accidentally reused descriptors. Resolve
// handles once and keep their operands alive until recording finishes.
Operands operands(const aigpuDrmInstruction& i) {
  bool destination = false;
  bool source = false;
  bool value = false;
  switch (i.operation) {
  case AIGPU_DRM_EXPECT:
    require(!i.lane, Code::invalid_argument, "EXPECT has no lane");
    source = true;
    value = true;
    break;
  case AIGPU_DRM_COPY:
  case AIGPU_DRM_BLIT:
    destination = true;
    source = true;
    break;
  case AIGPU_DRM_FILL64:
  case AIGPU_DRM_SIGNAL:
    destination = true;
    value = true;
    break;
  case AIGPU_DRM_WAIT:
    source = true;
    value = true;
    break;
  case AIGPU_DRM_FENCE:
    break;
  default:
    throw Error(Code::invalid_argument, "unknown queue operation");
  }
  require(destination == bool(i.destination) && source == bool(i.source),
          Code::invalid_argument, "incorrect queue operands");
  require((value || !i.value)
          && (i.operation == AIGPU_DRM_WAIT || !i.comparison)
          && (i.operation == AIGPU_DRM_FENCE || !i.scope),
          Code::invalid_argument, "unexpected queue argument");
  if (i.operation != AIGPU_DRM_BLIT) {
    require(!i.dst_row && !i.dst_plane && !i.src_row && !i.src_plane
            && !i.row_bytes && !i.rows && !i.planes,
            Code::invalid_argument, "strides or dimensions outside BLIT");
  }
  Operands result;
  if (destination) {
    result.destination = *get<drm::Region>(i.destination);
  }
  if (source) {
    result.source = *get<drm::Region>(i.source);
  }
  return result;
}

static void record(drm::Encoder& encoder, const aigpuDrmInstruction& i) {
  auto args = operands(i);
  switch (i.operation) {
  case AIGPU_DRM_EXPECT:
    encoder.expect(args.source, i.value);
    break;
  case AIGPU_DRM_COPY:
    encoder.copy(i.lane, args.destination, args.source);
    break;
  case AIGPU_DRM_BLIT:
    encoder.blit(i.lane, {args.destination, i.dst_row, i.dst_plane},
                 {args.source, i.src_row, i.src_plane}, i.row_bytes, i.rows, i.planes);
    break;
  case AIGPU_DRM_FILL64:
    encoder.fill64(i.lane, args.destination, i.value);
    break;
  case AIGPU_DRM_SIGNAL:
    encoder.signal(i.lane, args.destination, i.value);
    break;
  case AIGPU_DRM_WAIT:
    encoder.wait(i.lane, args.source, i.value,
                 choice(i.comparison, drm::Compare::different, "unknown semaphore comparison"));
    break;
  case AIGPU_DRM_FENCE:
    encoder.fence(i.lane, choice(i.scope, drm::Scope::gpu, "unknown fence scope"));
    break;
  default:
    throw Error(Code::internal_error, "unhandled queue operation");
  }
}

} // namespace aigpu::b2::capi::driver

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;

aigpuResult aigpuDrmProgramCreate(aigpuDrmLease lease, size_t count,
                                 const aigpuDrmInstruction* instructions, aigpuDrmProgram* program) {
  return driver::object<Program>(program, [&] {
    check_array(instructions, count, 65536);
    Encoder encoder(*get<Lease>(lease));
    for (size_t i = 0; i < count; ++i) {
      driver::record(encoder, instructions[i]);
    }
    return encoder.finish();
  });
}

aigpuResult aigpuDrmProgramCost(aigpuDrmProgram program, aigpuDrmCost* cost) {
  return driver::query(cost, [&] { return driver::cost(get<Program>(program)->cost()); });
}

aigpuResult aigpuDrmProgramRun(aigpuDrmProgram program, const aigpuDrmBudget* budget,
                              aigpuDrmReport* report) {
  return driver::object<Report>(report, [&] { return get<Program>(program)->run(driver::budget(budget)); });
}

aigpuResult aigpuDrmReportCheck(aigpuDrmReport report) {
  return driver::call([&] { get<Report>(report)->check(); });
}

aigpuResult aigpuDrmReportGet(aigpuDrmReport report, aigpuDrmReportInfo* info) {
  return driver::query(info, [&] {
    auto r = get<Report>(report);
    return aigpuDrmReportInfo{r->status, r->sweeps, r->faults, r->revision, r->attempts, r->completed,
                              r->read_bytes, r->written_bytes, r->lanes.size()};
  });
}

aigpuResult aigpuDrmReportLane(aigpuDrmReport report, size_t index, aigpuDrmLane* lane) {
  return driver::query(lane, [&] {
    auto owner = get<Report>(report);
    const auto& r = at(owner->lanes, index);
    return aigpuDrmLane{r.lane, r.commands, r.attempts, r.completed, r.waits, r.misses,
                        r.read_bytes, r.written_bytes, r.error, r.head.has_value(),
                        r.head.value_or(drm_aigpu_inspect{})};
  });
}
