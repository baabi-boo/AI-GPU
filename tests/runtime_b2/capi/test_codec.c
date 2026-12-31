// SPDX-License-Identifier: Apache-2.0
#include <aigpu/codec.h>
#include "check.h"

static const uint8_t block[] = {0x40, 'a', 'b', 'c', 'd'};
static const aigpuDecodeRequest lz4 = {AIGPU_CODEC_LZ4, 1, UINT32_C(0xed82cd11)};

static void direct(void) {
  aigpuDecoder decoder;
  aigpuDecoderOptions options;
  OK(aigpuDecoderOptionsInit(&options));
  CHECK(options.struct_size == sizeof(options));
  options.input_limit = 5;
  options.output_limit = 4;
  OK(aigpuDecoderCreateSoftware(&options, &decoder));
  aigpuObjectType type;
  OK(aigpuHandleType(decoder, &type));
  CHECK(type == AIGPU_TYPE_DECODER);
  uint8_t aliased[5];
  memcpy(aliased, block, sizeof(aliased));
  OK(aigpuDecoderDecode(decoder, &lz4, aliased, sizeof(aliased), aliased, 4));
  CHECK(!memcmp(aliased, "abcdd", 5));

  aigpuDecodeRequest request = lz4;
  uint8_t result[4] = {1, 2, 3, 4};
  request.crc32 ^= 1;
  EXPECT(AIGPU_MALFORMED_DATA, aigpuDecoderDecode(decoder, &request, block, 5, result, 4));
  CHECK(strstr(aigpuLastError(), "checksum") != NULL);
  request.verify_crc32 = 2;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuDecoderDecode(decoder, &request, block, 5, result, 4));
  request.format = 256;
  request.verify_crc32 = 0;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuDecoderDecode(decoder, &request, block, 5, result, 4));
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuDecoderDecode(decoder, &lz4, block, SIZE_MAX, result, 4));
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuDecoderDecode(decoder, &lz4, block, 5, result, SIZE_MAX));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuDecoderDecode(decoder, NULL, block, 5, result, 4));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuDecoderDecode(decoder, &lz4, NULL, 5, result, 4));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuDecoderDecode(decoder, &lz4, block, 5, NULL, 4));
  CHECK(!memcmp(result, "\1\2\3\4", 4));
  request = (aigpuDecodeRequest){AIGPU_CODEC_SNAPPY, 1, 0};
  OK(aigpuDecoderDecode(decoder, &request, "\0", 1, NULL, 0));
  EXPECT(AIGPU_MALFORMED_DATA, aigpuDecoderDecode(decoder, &request, NULL, 0, NULL, 0));

  aigpuDecoderStats stats;
  OK(aigpuDecoderGetStats(decoder, &stats));
  CHECK(stats.attempts == 4 && stats.succeeded == 2 && stats.failed == 2);
  CHECK(stats.input_bytes == 11 && stats.output_bytes == 4 && stats.raw_blocks == 4);
  CHECK(stats.stored_blocks == 0 && stats.checksum_errors == 1 && stats.port_cycles == 0);
  DROP(decoder);
  EXPECT(AIGPU_INVALID_HANDLE, aigpuDecoderGetStats(decoder, &stats));
  options.struct_size--;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuDecoderCreateSoftware(&options, &decoder));
}

static void batch(void) {
  aigpuDecoder decoder;
  OK(aigpuDecoderCreateSoftware(NULL, &decoder));
  aigpuContext context = host();
  aigpuStream lane = stream(context);
  aigpuBuffer first = allocate(context, 5);
  aigpuBuffer second = allocate(context, 5);
  aigpuBuffer a;
  aigpuBuffer b;
  OK(aigpuBufferSlice(first, 0, 4, &a));
  OK(aigpuBufferSlice(second, 0, 4, &b));
  upload(lane, first, block, 5);
  const uint8_t encoded[] = {0x40, 'w', 'x', 'y', 'z'};
  upload(lane, second, encoded, 5);
  aigpuDecodeJob jobs[] = {
    {b, first, {AIGPU_CODEC_LZ4, 0, 0}},
    {a, second, {AIGPU_CODEC_LZ4, 0, 0}}
  };
  aigpuCommand command;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuDecoderCommand(decoder, 513, jobs, &command));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuDecoderCommand(decoder, 1, NULL, &command));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuDecoderCommand(decoder, 0, NULL, &command));
  jobs[1].destination = b;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuDecoderCommand(decoder, 2, jobs, &command));
  jobs[1].destination = a;
  jobs[1].request.verify_crc32 = 1;
  OK(aigpuDecoderCommand(decoder, 2, jobs, &command));
  fail_work(lane, command, AIGPU_MALFORMED_DATA);
  uint8_t value[5];
  readback(lane, first, value, 5);
  CHECK(!memcmp(value, block, 5));
  readback(lane, second, value, 5);
  CHECK(!memcmp(value, encoded, 5));

  jobs[1].request.verify_crc32 = 0;
  OK(aigpuDecoderCommand(decoder, 2, jobs, &command));
  DROP(decoder);
  DROP(a);
  DROP(b);
  run(lane, command);
  readback(lane, first, value, 5);
  CHECK(!memcmp(value, "wxyzd", 5));
  readback(lane, second, value, 5);
  CHECK(!memcmp(value, "abcdz", 5));
  DROP(first);
  DROP(second);
  DROP(lane);
  DROP(context);
}

typedef struct {
  int calls;
  int destroys;
  int invalid;
} Failure;

static void destroy(void* data) {
  ((Failure*)data)->destroys++;
}

static aigpuResult disconnect(void* data, const aigpuDecodeDrive* drive, aigpuDecodeSample* sample) {
  Failure* test = data;
  CHECK(drive->reset && !drive->input_valid && !drive->request);
  ++test->calls;
  if (test->invalid) {
    sample->input_ready = 2;
    return AIGPU_SUCCESS;
  }
  return AIGPU_IO_ERROR;
}

static void failure(void) {
  Failure state = {0};
  aigpuDecoder decoder;
  aigpuDecoderOptions options;
  OK(aigpuDecoderOptionsInit(&options));
  options.cycle_limit = 0;
  EXPECT(AIGPU_INVALID_ARGUMENT,
         aigpuDecoderCreatePort(&options, disconnect, &state, destroy, &decoder));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuDecoderCreatePort(NULL, NULL, &state, destroy, &decoder));
  CHECK(!state.destroys);
  OK(aigpuDecoderCreatePort(NULL, disconnect, &state, destroy, &decoder));
  uint8_t output[4] = {7, 7, 7, 7};
  EXPECT(AIGPU_BACKEND_ERROR, aigpuDecoderDecode(decoder, &lz4, block, 5, output, 4));
  CHECK(state.calls == 2);
  state.invalid = 1;
  EXPECT(AIGPU_BACKEND_ERROR, aigpuDecoderDecode(decoder, &lz4, block, 5, output, 4));
  CHECK(!memcmp(output, "\7\7\7\7", 4));
  aigpuDecoderStats stats;
  OK(aigpuDecoderGetStats(decoder, &stats));
  CHECK(stats.failed == 2 && stats.protocol_errors == 1 && stats.port_cycles == 4);
  aigpuContext context = host();
  aigpuDecodeJob job = {allocate(context, 4), allocate(context, 5), lz4};
  aigpuCommand command;
  OK(aigpuDecoderCommand(decoder, 1, &job, &command));
  DROP(decoder);
  CHECK(!state.destroys);
  DROP(command);
  CHECK(state.destroys == 1);
  DROP(job.source);
  DROP(job.destination);
  DROP(context);
}

int main(void) {
  direct();
  batch();
  failure();
  puts("runtime_b2 C codec: PASS");
  return 0;
}
