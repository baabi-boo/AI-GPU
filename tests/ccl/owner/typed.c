// SPDX-License-Identifier: Apache-2.0
#include <aigpu/ccl/owner.h>

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned int checks;
static unsigned int launches;
static unsigned long long uploaded;

static void check(int ok, int line, const char* expression) {
  if (!ok) {
    fprintf(stderr, "typed:%d: %s (%s)\n", line, expression, aigpuCclOwnerLastError());
    exit(EXIT_FAILURE);
  }
  ++checks;
}

#define EXPECT(expression) check((expression), __LINE__, #expression)
#define OK(expression) EXPECT((expression) == AIGPU_CCL_OK)

struct representation {
  unsigned int width;
  uint32_t negative;
  double value;
  uint32_t invalid;
};

static const struct representation types[] = {
    [AIGPU_CCL_F32] = {4, 0x80000001, -0x1p-149, 0xff800000},
    [AIGPU_CCL_F16] = {2, 0x8001, -0x1p-24, 0x7c00},
    [AIGPU_CCL_BF16] = {2, 0x8001, -0x1p-133, 0x7f81},
    [AIGPU_CCL_E4M3FN] = {1, 0x81, -0x1p-9, 0xff},
    [AIGPU_CCL_E5M2] = {1, 0x81, -0x1p-16, 0xfc},
    [AIGPU_CCL_I8] = {1, 0x80, -128.0, 0},
};

static void write_code(unsigned char* data, uint32_t code, unsigned int width) {
  for (unsigned int i = 0; i < width; ++i) {
    data[i] = (unsigned char)(code >> (i * 8));
  }
}

static void check_pair(aigpuCclOwner engine, uint32_t query, uint32_t table, int device) {
  const struct representation a = types[query];
  const struct representation b = types[table];
  const aigpuCclOwnerShape shape = {sizeof(shape), AIGPU_CCL_OWNER_DOT, 4, 1, 2, 1, 1, 1, 2, 2, 0, 0};
  _Alignas(8) unsigned char vector[5] = {0};
  _Alignas(8) unsigned char tile[9] = {0};
  aigpuCclOwnerTypedInput input = {vector + 1, NULL, NULL, a.width, 0, 0};
  aigpuCclOwnerPair result = {0};
  aigpuCclOwnerReceipt receipt = {0};
  aigpuCclOwnerPlan plan;
  aigpuCclOwnerProgress progress;
  aigpuCclOwnerToken token = 0;
  // Both matrices start unaligned. Only the byte-oriented API accepts this.
  OK(aigpuCclOwnerEstimateTyped(engine, &shape, query, table, &plan));
  EXPECT(plan.products == 2 && plan.pairs == 1 && plan.scan_rows == 2);
  EXPECT(plan.maximum_tile == 2 && plan.minimum_pushes == 1);
  EXPECT(plan.host_bytes == 64 + a.width + (device ? 40 : 4));
  EXPECT(plan.device_bytes == (device ? 56 + a.width + 2 * b.width : 0));
  EXPECT(plan.upload_bytes == (device ? 40 + a.width + 2 * b.width : 0));
  EXPECT(plan.download_bytes == (device ? 56u : 0u));
  if (a.invalid) {
    write_code(vector + 1, a.invalid, a.width);
    EXPECT(aigpuCclOwnerBeginTyped(engine, &shape, query, table, &input, &token) == AIGPU_CCL_NON_FINITE);
  }
  write_code(vector + 1, a.negative, a.width);
  --input.query_bytes;
  EXPECT(aigpuCclOwnerBeginTyped(engine, &shape, query, table, &input, &token)
         == AIGPU_CCL_INVALID_ARGUMENT);
  EXPECT(token == 0);
  ++input.query_bytes;
  OK(aigpuCclOwnerBeginTyped(engine, &shape, query, table, &input, &token));
  memset(vector, 0, sizeof(vector));
  write_code(tile + 1, b.negative, b.width);
  EXPECT(aigpuCclOwnerPushTyped(engine, token, 1, 2, table ^ 1, tile + 1, 2 * b.width)
         == AIGPU_CCL_INVALID_ARGUMENT);
  EXPECT(aigpuCclOwnerPushTyped(engine, token, 1, 2, table, tile + 1, UINT64_MAX)
         == AIGPU_CCL_INVALID_ARGUMENT);
  EXPECT(aigpuCclOwnerPushTyped(engine, token, 1, 2, table, NULL, 2 * b.width)
         == AIGPU_CCL_INVALID_ARGUMENT);
  if (table != AIGPU_CCL_F32) {
    const float plain[2] = {1.0f, 2.0f};
    EXPECT(aigpuCclOwnerPush(engine, token, 1, 2, plain, 2) == AIGPU_CCL_INVALID_ARGUMENT);
  }
  if (b.invalid) {
    // The second row is padding. It must be validated as well.
    write_code(tile + 1 + b.width, b.invalid, b.width);
    EXPECT(aigpuCclOwnerPushTyped(engine, token, 1, 2, table, tile + 1, 2 * b.width)
           == AIGPU_CCL_NON_FINITE);
    write_code(tile + 1 + b.width, 0, b.width);
  }
  OK(aigpuCclOwnerInspect(engine, token, &progress));
  EXPECT(progress.next == 1 && !progress.pushes && !progress.aborted);
  OK(aigpuCclOwnerPushTyped(engine, token, 1, 2, table, tile + 1, 2 * b.width));
  memset(tile, 0, sizeof(tile));
  OK(aigpuCclOwnerFinish(engine, token, &result, 1, &receipt));
  EXPECT(result.row == 1 && result.score == a.value * b.value);
  EXPECT(receipt.pushes == 1 && receipt.products == 1 && receipt.considered == 1);
  EXPECT(receipt.filtered == 1 && !receipt.sentinels);
  EXPECT(receipt.launches == (device ? 1u : 0u));
  EXPECT(receipt.upload_bytes == plan.upload_bytes && receipt.download_bytes == plan.download_bytes);
  launches += receipt.launches;
  uploaded += receipt.upload_bytes;
}

static void residual(aigpuCclOwner engine) {
  const aigpuCclOwnerShape shape = {sizeof(shape), AIGPU_CCL_OWNER_DOT, 4, 0, 4, 3, 1, 4,
                                   AIGPU_CCL_OWNER_NO_PADDING, 2, 1, 0};
  // Largest binary16 multiplied by largest BF16 cancels exactly.
  // The surviving product is smaller than a binary32 subnormal.
  const uint16_t query[] = {0x7bff, 1, 0x7bff};
  const uint16_t values[][3] = {{0x7f7f, 1, 0xff7f}, {0x7f7f, 0x8001, 0xff7f},
                                {0x7f7f, 0x7f7f, 0x7f7f}, {0x7f7f, 1, 0xff7f}};
  const uint64_t offsets[] = {0, 1};
  const uint32_t denied[] = {2};
  aigpuCclOwnerTypedInput input = {query, offsets, denied, sizeof(query), 2, 1};
  aigpuCclOwnerPair output[4] = {{0}};
  aigpuCclOwnerToken token;
  aigpuCclOwnerReceipt receipt;
  OK(aigpuCclOwnerBeginTyped(engine, &shape, AIGPU_CCL_F16, AIGPU_CCL_BF16, &input, &token));
  OK(aigpuCclOwnerPushTyped(engine, token, 0, 2, AIGPU_CCL_BF16, values, 12));
  OK(aigpuCclOwnerPushTyped(engine, token, 2, 2, AIGPU_CCL_BF16, values + 2, 12));
  OK(aigpuCclOwnerFinish(engine, token, output, 4, &receipt));
  EXPECT(output[0].row == 0 && output[0].score == 0x1p-157);
  EXPECT(output[1].row == 3 && output[1].score == 0x1p-157);
  EXPECT(output[2].row == 1 && output[2].score == -0x1p-157);
  EXPECT(output[3].row == -1 && output[3].score == -INFINITY);
  EXPECT(receipt.pushes == 2 && receipt.products == 9 && receipt.filtered == 1);
  EXPECT(receipt.launches == (receipt.backend == AIGPU_CCL_OWNER_SIMX ? 2u : 0u));
  launches += receipt.launches;
  uploaded += receipt.upload_bytes;
}

static void contracts(aigpuCclOwner engine) {
  const aigpuCclOwnerShape shape = {sizeof(shape), AIGPU_CCL_OWNER_DOT, 1, 0, 1, 1, 1, 1,
                                   AIGPU_CCL_OWNER_NO_PADDING, 1, 0, 0};
  const float one = 1.0f;
  const uint16_t half = 0x3800;
  const aigpuCclOwnerTypedInput input = {&half, NULL, NULL, 2, 0, 0};
  const aigpuCclOwnerInput legacy = {&one, NULL, NULL, 1, 0, 0};
  aigpuCclOwnerToken token = 0;
  aigpuCclOwnerPair output;
  aigpuCclOwnerReceipt receipt;
  aigpuCclOwnerPlan plan = {0};
  EXPECT(aigpuCclOwnerEstimateTyped(engine, &shape, 256, 0, &plan) == AIGPU_CCL_INVALID_ARGUMENT);
  EXPECT(aigpuCclOwnerEstimateTyped(engine, &shape, 0, 257, &plan) == AIGPU_CCL_INVALID_ARGUMENT);
  EXPECT(!plan.scan_rows);
  EXPECT(aigpuCclOwnerBeginTyped(engine, &shape, AIGPU_CCL_F16, UINT32_MAX, &input, &token)
         == AIGPU_CCL_INVALID_ARGUMENT);
  EXPECT(!token);
  OK(aigpuCclOwnerBeginTyped(engine, &shape, AIGPU_CCL_F16, AIGPU_CCL_F32, &input, &token));
  OK(aigpuCclOwnerPush(engine, token, 0, 1, &one, 1));
  OK(aigpuCclOwnerFinish(engine, token, &output, 1, &receipt));
  EXPECT(output.row == 0 && output.score == 0.5);
  launches += receipt.launches;
  uploaded += receipt.upload_bytes;
  OK(aigpuCclOwnerBegin(engine, &shape, &legacy, &token));
  OK(aigpuCclOwnerPushTyped(engine, token, 0, 1, AIGPU_CCL_F32, &one, sizeof(one)));
  OK(aigpuCclOwnerFinish(engine, token, &output, 1, &receipt));
  EXPECT(output.row == 0 && output.score == 1.);
  launches += receipt.launches;
  uploaded += receipt.upload_bytes;
}

int main(int argc, char** argv) {
  EXPECT(argc == 1 || argc == 2);
  int device = argc == 2;
  aigpuCclOwnerOptions options;
  aigpuCclOwner engine;
  OK(aigpuCclOwnerDefaults(device ? AIGPU_CCL_OWNER_SIMX : AIGPU_CCL_OWNER_HOST, &options));
  if (device) {
    options.image = argv[1];
  }
  OK(aigpuCclOwnerOpen(&options, &engine));
  for (uint32_t query = AIGPU_CCL_F32; query <= AIGPU_CCL_I8; ++query) {
    for (uint32_t table = AIGPU_CCL_F32; table <= AIGPU_CCL_I8; ++table) {
      check_pair(engine, query, table, device);
    }
  }
  residual(engine);
  contracts(engine);
  OK(aigpuCclOwnerClose(engine));
  EXPECT(launches == (device ? 40u : 0u));
  printf("owner typed C17 %s: %u checks, %u launches, %llu uploaded bytes\n",
         device ? "SimX" : "host", checks, launches, uploaded);
  return EXIT_SUCCESS;
}
