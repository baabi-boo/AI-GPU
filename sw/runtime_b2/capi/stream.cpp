// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::capi {

std::vector<Ticket> tickets(std::size_t count, const aigpuTicket* waits) {
  return objects<Ticket>(count, waits, 65536);
}

aigpuCompletion completion(Completion value) {
  return {status(value.status), status(value.cause), value.origin};
}

Code report(Completion value, aigpuCompletion* result) {
  if (result) {
    *result = completion(value);
  }
  return value.status;
}

aigpuProfile profile(const Profile& value) {
  aigpuProfile result{};
  result.context = value.context;
  result.job = value.job;
  result.stream = value.stream;
  result.queued_ns = value.queued_ns;
  result.start_ns = value.start_ns;
  result.finish_ns = value.finish_ns;
  result.bytes_read = value.bytes_read;
  result.bytes_written = value.bytes_written;
  result.dependency_count = value.dependency_count;
  result.hazards = value.hazards;
  result.worker = value.worker;
  result.priority = static_cast<aigpuPriority>(value.priority);
  result.completion = completion(value.completion);
  fixed_text(result.kind, name(value.kind));
  fixed_text(result.label, value.label);
  return result;
}

} // namespace aigpu::b2::capi

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace {

template <typename Function>
aigpuResult stamp(aigpuEvent event, uint64_t* generation, aigpuTicket* ticket, Function function) {
  return invoke([&] {
    Output<Ticket> result(ticket);
    require(generation != ticket, Code::invalid_argument, "generation and ticket must not alias");
    Stamp value = function(*get<Event>(event));
    if (generation) {
      *generation = value.generation;
    }
    result.commit(std::move(value.ticket));
  });
}

} // namespace

aigpuResult aigpuStreamSubmit(aigpuStream stream, aigpuCommand command, size_t wait_count,
                              const aigpuTicket* waits, aigpuTicket* ticket) {
  return create<Ticket>(ticket, [&] {
    return get<Stream>(stream)->submit(*get<Command>(command), tickets(wait_count, waits));
  });
}

aigpuResult aigpuStreamWait(aigpuStream stream, aigpuTicket before, aigpuTicket* ticket) {
  return create<Ticket>(ticket, [&] {
    return get<Stream>(stream)->wait(*get<Ticket>(before));
  });
}

aigpuResult aigpuStreamUpload(aigpuStream stream, aigpuBuffer destination, const void* source,
                              size_t bytes, aigpuTicket* ticket) {
  return create<Ticket>(ticket, [&] {
    return get<Stream>(stream)->upload(*get<Buffer>(destination), source, bytes);
  });
}

aigpuResult aigpuStreamCopy(aigpuStream stream, aigpuBuffer destination, aigpuBuffer source,
                            aigpuTicket* ticket) {
  return create<Ticket>(ticket, [&] {
    return get<Stream>(stream)->copy(*get<Buffer>(destination), *get<Buffer>(source));
  });
}

aigpuResult aigpuStreamFill(aigpuStream stream, aigpuBuffer destination, uint8_t value,
                            aigpuTicket* ticket) {
  return create<Ticket>(ticket, [&] {
    return get<Stream>(stream)->fill(*get<Buffer>(destination), value);
  });
}

aigpuResult aigpuStreamDownload(aigpuStream stream, aigpuBuffer source, aigpuReadback* readback) {
  return create<Readback>(readback, [&] {
    return get<Stream>(stream)->download(*get<Buffer>(source));
  });
}

aigpuResult aigpuStreamRetire(aigpuStream stream, aigpuBuffer whole, aigpuTicket* ticket) {
  return create<Ticket>(ticket, [&] {
    return get<Stream>(stream)->retire(*get<Buffer>(whole));
  });
}

aigpuResult aigpuReadbackTicket(aigpuReadback readback, aigpuTicket* ticket) {
  return create<Ticket>(ticket, [&] {
    return get<Readback>(readback)->ticket();
  });
}

aigpuResult aigpuReadbackCopy(aigpuReadback readback, void* destination, size_t capacity,
                              size_t* bytes) {
  return invoke([&] {
    require(bytes && (destination || !capacity), Code::invalid_argument,
            "invalid readback destination");
    const auto owner = get<Readback>(readback);
    const auto& data = owner->get();
    copy_bytes(data.data(), data.size(), destination, capacity, bytes);
  });
}

aigpuResult aigpuEventCreate(aigpuEvent* event) {
  return invoke([&] {
    Output<Event>(event).emplace();
  });
}

aigpuResult aigpuEventRecord(aigpuEvent event, aigpuStream stream, uint64_t* generation,
                             aigpuTicket* ticket) {
  return stamp(event, generation, ticket, [&](const Event& source) {
    return source.record(*get<Stream>(stream));
  });
}

aigpuResult aigpuEventSnapshot(aigpuEvent event, uint64_t* generation, aigpuTicket* ticket) {
  return stamp(event, generation, ticket, [](const Event& source) {
    return source.snapshot();
  });
}

aigpuResult aigpuEventWait(aigpuEvent event, aigpuStream stream, aigpuTicket* ticket) {
  return create<Ticket>(ticket, [&] {
    return get<Event>(event)->wait(*get<Stream>(stream));
  });
}

aigpuResult aigpuTicketId(aigpuTicket ticket, uint64_t* id) {
  return invoke([&] {
    output(id) = get<Ticket>(ticket)->id();
  });
}

aigpuResult aigpuTicketQuery(aigpuTicket ticket, aigpuCompletion* result) {
  return invoke([&] {
    return report(get<Ticket>(ticket)->query(), result);
  });
}

aigpuResult aigpuTicketWait(aigpuTicket ticket, uint64_t timeout_ns, aigpuCompletion* result) {
  return invoke([&] {
    return report(get<Ticket>(ticket)->wait_for(timeout(timeout_ns)), result);
  });
}

aigpuResult aigpuTicketCancel(aigpuTicket ticket, uint32_t* accepted) {
  return invoke([&] {
    auto& result = output(accepted);
    result = get<Ticket>(ticket)->cancel();
  });
}

aigpuResult aigpuTicketProfile(aigpuTicket ticket, aigpuProfile* info) {
  return invoke([&] {
    output(info) = profile(get<Ticket>(ticket)->profile());
  });
}

aigpuResult aigpuTicketMessage(aigpuTicket ticket, char* destination, size_t capacity, size_t* bytes) {
  return invoke([&] {
    copy_text(get<Ticket>(ticket)->message(), destination, capacity, bytes);
  });
}
