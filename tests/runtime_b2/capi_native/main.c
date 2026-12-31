// SPDX-License-Identifier: Apache-2.0
#include "cases.h"

static aigpuNativeImage from_bytes(const char* path) {
  FILE* input = fopen(path, "rb");
  CHECK(input);
  CHECK(fseek(input, 0, SEEK_END) == 0);
  long length = ftell(input);
  CHECK(length > 16);
  rewind(input);
  uint8_t* data = malloc((size_t)length);
  CHECK(data && fread(data, 1, (size_t)length, input) == (size_t)length);
  CHECK(!fclose(input));
  aigpuNativeImage image;
  EXPECT(AIGPU_MALFORMED_DATA, aigpuNativeImageParse(data, 16, NULL, &image));
  OK(aigpuNativeImageParse(data, (size_t)length, NULL, &image));
  free(data);
  return image;
}

static void load(fixture* test, const char* path) {
  aigpuNativeImage image, copy;
  aigpuNativeImageLimits limits;
  OK(aigpuNativeImageLimitsInit(&limits));
  CHECK(limits.struct_size == sizeof(limits));
  OK(aigpuNativeImageRead(path, &limits, &image));
  limits.file_bytes = 3;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuNativeImageRead(path, &limits, &copy));
  limits.struct_size = 0;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeImageRead(path, &limits, &copy));
  copy = from_bytes(path);
  aigpuNativeImageInfo data, other;
  OK(aigpuNativeImageGetInfo(image, &data));
  OK(aigpuNativeImageGetInfo(copy, &other));
  CHECK(data.base == other.base && data.memory_bytes == other.memory_bytes);
  CHECK(data.payload_bytes == other.payload_bytes && data.entries == other.entries);
  CHECK(data.memory_bytes >= data.payload_bytes && data.payload_bytes && data.entries);
  uint64_t pc = UINT64_MAX;
  for (size_t i = 0; i < data.entries; ++i) {
    size_t bytes = 0;
    uint64_t address;
    OK(aigpuNativeImageEntry(image, i, &address, NULL, 0, &bytes));
    CHECK(bytes > 1 && address >= data.base && address < data.base + data.memory_bytes);
    char* name = malloc(bytes);
    CHECK(name);
    EXPECT(AIGPU_OUT_OF_RANGE, aigpuNativeImageEntry(copy, i, &address, name, bytes - 1, &bytes));
    OK(aigpuNativeImageEntry(copy, i, &address, name, bytes, &bytes));
    CHECK(strlen(name) + 1 == bytes);
    if (strcmp(name, "affine3") == 0) {
      pc = address;
    }
    free(name);
  }
  CHECK(pc != UINT64_MAX);
  OK(aigpuNativeModuleLoad(test->device, copy, &test->module));
  DROP(image);
  DROP(copy);
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeModuleKernel(test->module, "no-entry", &test->kernel));
  OK(aigpuNativeModuleKernel(test->module, "affine3", &test->kernel));
  aigpuDimensions hint;
  uint64_t entry;
  OK(aigpuNativeKernelInfo(test->kernel, &entry, &hint));
  CHECK(entry == pc && hint.x && hint.y && hint.z);
}

static void session(fixture* test) {
  uint32_t available = 0;
  OK(aigpuNativeDeviceCount(&available));
  CHECK(available);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuNativeDeviceOpen("simx", available, &test->device));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeDeviceOpen("rtlsim", 0, &test->device));
  OK(aigpuNativeDeviceOpen("simx", 0, &test->device));
  aigpuNativeDevice duplicate;
  EXPECT(AIGPU_BUSY, aigpuNativeDeviceOpen("simx", 0, &duplicate));
  aigpuNativeDeviceInfo caps;
  OK(aigpuNativeDeviceGetInfo(test->device, &caps));
  CHECK(caps.ordinal == 0 && caps.xlen == 64 && caps.threads && caps.warps && caps.cores);
  CHECK((caps.isa & VX_ISA_EXT_TCU) && caps.line_bytes && caps.global_bytes && caps.local_bytes);
  OK(aigpuNativeQueueCreate(test->device, NULL, &test->queue));
  test->ctx = host();
  test->lane = stream(test->ctx);
  OK(aigpuNativeBridgeCreate(test->lane, test->queue, &test->bridge));
  aigpuContext alt = host();
  aigpuStream lane = stream(alt);
  aigpuNativeBridge other;
  EXPECT(AIGPU_WRONG_CONTEXT, aigpuNativeBridgeCreate(lane, test->queue, &other));
  DROP(lane);
  DROP(alt);
}

int main(int argc, char** argv) {
  CHECK(argc == 2);
  fixture test = {0};
  if (strcmp(argv[1], "--unset") == 0) {
    EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeDeviceOpen("simx", 0, &test.device));
    EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeDeviceOpen(NULL, 0, &test.device));
    return 0;
  }
  session(&test);
  check_dma(test);
  load(&test, argv[1]);
  check_dispatch(test);
  check_pipeline(test);
  check_client(test);
  OK(aigpuContextClose(test.ctx));
  OK(aigpuNativeQueueFinish(test.queue));
  aigpuNativeQueueStats stats;
  OK(aigpuNativeQueueGetStats(test.queue, &stats));
  CHECK(stats.submitted && stats.submitted == stats.retired && !stats.failed);
  CHECK(!stats.in_flight && !stats.staging_bytes && stats.launches && stats.batches);
  CHECK(stats.host_to_device && stats.device_to_host && stats.filled);
  DROP(test.device);
  DROP(test.kernel);
  DROP(test.module);
  DROP(test.bridge);
  DROP(test.queue);
  DROP(test.lane);
  DROP(test.ctx);
  printf("runtime_b2 C native SimX: %llu kernel launches, %llu batches: PASS\n",
         (unsigned long long)stats.launches, (unsigned long long)stats.batches);
  return 0;
}
