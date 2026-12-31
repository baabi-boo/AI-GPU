// SPDX-License-Identifier: Apache-2.0
#include "cases.h"

enum { COUNT_BYTES = 233 };

typedef struct {
  aigpuNativeQueue queue;
  uint8_t contents[COUNT_BYTES];
  aigpuResult result;
  size_t entered;
  size_t released;
} external;

static void destroy(void* data) {
  ++((external*)data)->released;
}

static aigpuResult raw(void* data, vx_device_h device, vx_queue_h queue, vx_module_h module,
                       const aigpuNativeArgument* buffers, size_t device_count,
                       const aigpuArgument* host, size_t host_count) {
  external* state = data;
  ++state->entered;
  CHECK(device && queue && module);
  CHECK(device_count == 1 && buffers && buffers[0].bytes == COUNT_BYTES);
  CHECK(buffers[0].offset == 7 && buffers[0].mode == AIGPU_READ_WRITE);
  uint64_t base;
  CHECK(vx_buffer_address(buffers[0].allocation, &base) == VX_SUCCESS);
  CHECK(base + buffers[0].offset == buffers[0].address);
  uint64_t cores;
  CHECK(vx_device_query(device, VX_CAPS_NUM_CORES, &cores) == VX_SUCCESS && cores);
  vx_kernel_h kernel = NULL;
  CHECK(vx_module_get_kernel(module, "affine3", &kernel) == VX_SUCCESS);
  CHECK(vx_kernel_release(kernel) == VX_SUCCESS);
  EXPECT(AIGPU_WOULD_DEADLOCK, aigpuNativeQueueFlush(state->queue));
  if (!host_count) {
    CHECK(!host);
    CHECK(vx_enqueue_write(queue, buffers[0].allocation, buffers[0].offset,
                           state->contents, COUNT_BYTES, 0, NULL, NULL) == VX_SUCCESS);
  } else {
    CHECK(host_count == 1 && host && !host[0].input && host[0].output);
    CHECK(host[0].bytes == COUNT_BYTES && host[0].mode == AIGPU_WRITE);
    CHECK(vx_enqueue_read(queue, host[0].output, buffers[0].allocation, buffers[0].offset,
                          COUNT_BYTES, 0, NULL, NULL) == VX_SUCCESS);
  }
  return state->result;
}

void check_client(fixture test) {
  external state = {.queue = test.queue, .result = AIGPU_SUCCESS};
  for (unsigned i = 0; i < COUNT_BYTES; ++i) {
    state.contents[i] = (uint8_t)(3 * i + 19);
  }
  aigpuNativeBuffer parent = device_buffer(test, 256), sub;
  OK(aigpuNativeSlice(parent, 7, COUNT_BYTES, &sub));
  DROP(parent);
  aigpuNativeUse invalid = {sub, 17};
  aigpuNativeClient client;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeClientCreate(raw, &state, destroy, test.module,
                                                         1, &invalid, &client));
  CHECK(!state.released);
  aigpuNativeUse operand = {sub, AIGPU_READ_WRITE};
  OK(aigpuNativeClientCreate(raw, &state, destroy, test.module, 1, &operand, &client));
  DROP(sub);
  state.result = AIGPU_PENDING;
  EXPECT(AIGPU_CALLBACK_FAILED, aigpuNativeQueueExclusive(test.queue, client));
  state.result = AIGPU_SUCCESS;
  OK(aigpuNativeQueueExclusive(test.queue, client));
  aigpuBuffer storage = allocate(test.ctx, COUNT_BYTES);
  aigpuUse use = {storage, AIGPU_WRITE};
  aigpuCommand command;
  OK(aigpuNativeClientCommand(test.bridge, client, "external read", 1, &use, &command));
  DROP(client);
  CHECK(state.entered == 2 && !state.released);
  state.result = AIGPU_MALFORMED_DATA;
  OK(aigpuRetain(command));
  fail_work(test.lane, command, AIGPU_MALFORMED_DATA);
  uint8_t actual[COUNT_BYTES];
  readback(test.lane, storage, actual, sizeof(actual));
  for (size_t i = 0; i < COUNT_BYTES; ++i) {
    CHECK(actual[i] == 0);
  }
  state.result = AIGPU_SUCCESS;
  aigpuTicket ticket = submit(test.lane, command);
  OK(aigpuTicketWait(ticket, AIGPU_WAIT_FOREVER, NULL));
  aigpuProfile profile;
  OK(aigpuTicketProfile(ticket, &profile));
  CHECK(profile.bytes_read == COUNT_BYTES && profile.bytes_written == 2 * COUNT_BYTES);
  DROP(ticket);
  readback(test.lane, storage, actual, sizeof(actual));
  CHECK(!memcmp(actual, state.contents, COUNT_BYTES));
  CHECK(state.entered == 4 && state.released == 1);
  DROP(storage);
}
