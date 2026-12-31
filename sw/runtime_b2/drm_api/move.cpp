// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;
using aigpu::b2::Code;
using aigpu::b2::Error;

aigpuResult aigpuDrmMoveCreate(const aigpuDrmInstruction* operation, const aigpuDrmPacketLimits* limits,
                              aigpuDrmMove* move) {
  return driver::object<PageMove>(move, [&] {
    const auto& i = input(operation);
    require(!i.lane, Code::invalid_argument, "page move must be lane independent");
    auto args = driver::operands(i);
    PacketLimits options;
    if (limits) {
      options = {limits->pages, limits->bytes, limits->commands};
    }
    switch (i.operation) {
    case AIGPU_DRM_COPY:
      return PageMove::copy(args.destination, args.source, options);
    case AIGPU_DRM_BLIT:
      return PageMove::blit({args.destination, i.dst_row, i.dst_plane},
                            {args.source, i.src_row, i.src_plane},
                            i.row_bytes, i.rows, i.planes, options);
    case AIGPU_DRM_FILL64:
      return PageMove::fill64(args.destination, i.value, options);
    default:
      throw Error(Code::invalid_argument, "operation cannot be split into page moves");
    }
  });
}

aigpuResult aigpuDrmMoveGet(aigpuDrmMove move, aigpuDrmMoveCost* cost) {
  return driver::query(cost, [&] {
    auto c = get<PageMove>(move)->cost();
    return aigpuDrmMoveCost{c.payload_bytes, c.queue_read_bytes, c.page_references, c.peak_pages,
                            c.copies, c.signals, c.commands, c.reverse};
  });
}

aigpuResult aigpuDrmMovePacket(aigpuDrmMove move, size_t index, aigpuDrmPacket* packet) {
  return driver::query(packet, [&] {
    auto p = get<PageMove>(move)->packet(index);
    return aigpuDrmPacket{p.kind == PacketKind::signal, p.destination_offset, p.source_offset, p.bytes,
                          p.source_pages, p.destination_pages, p.shared_pages, p.pages()};
  });
}

aigpuResult aigpuDrmMoveBatches(aigpuDrmMove move, uint32_t lane, uint32_t packets,
                               aigpuDrmBatches* batches) {
  return driver::object<PageBatches>(batches, [&] { return get<PageMove>(move)->batches(lane, packets); });
}

aigpuResult aigpuDrmBatchesCost(aigpuDrmBatches batches, aigpuDrmCost* cost) {
  return driver::query(cost, [&] { return driver::cost(get<PageBatches>(batches)->cost()); });
}

aigpuResult aigpuDrmBatchesSize(aigpuDrmBatches batches, size_t* count) {
  return driver::query(count, [&] { return get<PageBatches>(batches)->size(); });
}

aigpuResult aigpuDrmBatchesAt(aigpuDrmBatches batches, size_t index, aigpuDrmProgram* program) {
  return driver::object<Program>(program, [&] { return get<PageBatches>(batches)->program(index); });
}

aigpuResult aigpuDrmBatchesRun(aigpuDrmBatches batches, const aigpuDrmBudget* budget,
                              aigpuDrmBatchReport* report) {
  return driver::object<BatchReport>(report, [&] {
    return get<PageBatches>(batches)->run(driver::budget(budget));
  });
}

aigpuResult aigpuDrmBatchCheck(aigpuDrmBatchReport report) {
  return driver::call([&] { get<BatchReport>(report)->check(); });
}

aigpuResult aigpuDrmBatchGet(aigpuDrmBatchReport report, aigpuDrmBatchInfo* info) {
  return driver::query(info, [&] {
    auto r = get<BatchReport>(report);
    return aigpuDrmBatchInfo{r->status, r->programs, r->complete, r->retired, r->service_count,
                             r->read_bytes, r->written_bytes, r->reports.size()};
  });
}

aigpuResult aigpuDrmBatchAt(aigpuDrmBatchReport report, size_t index, aigpuDrmReport* program_report) {
  return driver::object<Report>(program_report, [&] {
    return at(get<BatchReport>(report)->reports, index);
  });
}
