// SPDX-License-Identifier: Apache-2.0
#include <aigpu/ccl/owner.h>

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static size_t checks;
static unsigned int launches;

static void check(int status, int line, const char* expr) {
  if (!status) {
    fprintf(stderr, "owner client:%d: %s failed (%s)\n", line, expr, aigpuCclOwnerLastError());
    exit(EXIT_FAILURE);
  }
  ++checks;
}

#define EXPECT(expr) check((expr), __LINE__, #expr)
#define SUCCESS(expr) EXPECT((expr) == AIGPU_CCL_OK)

static void scan(aigpuCclOwner handle, uint32_t backend, uint32_t metric) {
  aigpuCclOwnerShape shape = {sizeof(shape), metric, 9, 1, 6, 2, 3, 4, 4, 3, 10, 0};
  float vectors[] = {1, 0, 0, 1, 0, 0};
  uint64_t offsets[] = {0, 4, 5, 10};
  uint32_t excluded[] = {0, 2, 6, 8, 3, 1, 2, 3, 5, 6};
  aigpuCclOwnerInput input = {vectors, offsets, excluded, 6, 4, 10};
  const float tile[] = {1, 0, 2, 0, 0, 1, 1, 1, -1, 1, 0, -2};
  aigpuCclOwnerPair pairs[12] = {{0}};
  aigpuCclOwnerPlan plan;
  aigpuCclOwnerReceipt receipt = {0};
  aigpuCclOwnerProgress state;
  aigpuCclOwnerToken token = 0;

  SUCCESS(aigpuCclOwnerEstimate(handle, &shape, &plan));
  EXPECT(plan.maximum_tile == 3 && plan.minimum_pushes == 2);
  EXPECT(plan.capacity == 4 && plan.pairs == 12);
  EXPECT(plan.products == 36 && plan.scan_rows == 6);
  EXPECT(plan.host_bytes >= 12 * sizeof(*pairs));
  EXPECT((plan.device_bytes > 0) == (backend == AIGPU_CCL_OWNER_SIMX));
  vectors[3] = NAN;
  EXPECT(aigpuCclOwnerBegin(handle, &shape, &input, &token) == AIGPU_CCL_NON_FINITE);
  EXPECT(!token && *aigpuCclOwnerLastError());
  vectors[3] = 1;
  excluded[0] = 2;
  EXPECT(aigpuCclOwnerBegin(handle, &shape, &input, &token) == AIGPU_CCL_INVALID_ARGUMENT);
  excluded[0] = 0;
  SUCCESS(aigpuCclOwnerBegin(handle, &shape, &input, &token));
  EXPECT(token && !*aigpuCclOwnerLastError());
  aigpuCclOwnerToken unused = 0;
  EXPECT(aigpuCclOwnerBegin(handle, &shape, &input, &unused) == AIGPU_CCL_INVALID_ORDER);
  EXPECT(!unused);
  vectors[0] = INFINITY;
  excluded[1] = shape.rows;
  offsets[2] = UINT64_MAX;
  shape.width = 99;
  SUCCESS(aigpuCclOwnerInspect(handle, token, &state));
  EXPECT(state.next == 1 && state.remaining == 6 && !state.pushes && !state.aborted);
  EXPECT(aigpuCclOwnerPush(handle, token, 0, 1, tile, 2) == AIGPU_CCL_INVALID_ORDER);
  EXPECT(aigpuCclOwnerPush(handle, token, 1, 4, tile, 8) == AIGPU_CCL_INVALID_SHAPE);
  EXPECT(aigpuCclOwnerPush(handle, token, 1, 1, tile, 1) == AIGPU_CCL_INVALID_ARGUMENT);
  SUCCESS(aigpuCclOwnerPush(handle, token, 1, 1, tile, 2));
  SUCCESS(aigpuCclOwnerInspect(handle, token, &state));
  EXPECT(state.next == 2 && state.remaining == 5 && state.pushes == 1 && !state.aborted);
  EXPECT(aigpuCclOwnerFinish(handle, token, pairs, 12, &receipt) == AIGPU_CCL_INVALID_ORDER);
  EXPECT(aigpuCclOwnerPush(handle, token, 2, 2, vectors, 4) == AIGPU_CCL_NON_FINITE);
  SUCCESS(aigpuCclOwnerPush(handle, token, 2, 2, tile + 2, 4));
  SUCCESS(aigpuCclOwnerPush(handle, token, 4, 3, tile + 6, 6));
  SUCCESS(aigpuCclOwnerInspect(handle, token, &state));
  EXPECT(state.next == 7 && !state.remaining && state.pushes == 3 && !state.aborted);
  EXPECT(aigpuCclOwnerFinish(handle, token, pairs, 11, &receipt) == AIGPU_CCL_INVALID_ARGUMENT);
  EXPECT(aigpuCclOwnerFinish(handle, token, pairs, 12, (void*)pairs) == AIGPU_CCL_INVALID_ARGUMENT);
  EXPECT(aigpuCclOwnerFinish(handle, token, NULL, 12, &receipt) == AIGPU_CCL_INVALID_ARGUMENT);
  EXPECT(!pairs[0].row && !receipt.backend);
  SUCCESS(aigpuCclOwnerFinish(handle, token, pairs, 12, &receipt));
  EXPECT(aigpuCclOwnerInspect(handle, token, &state) == AIGPU_CCL_INVALID_HANDLE);
  EXPECT(aigpuCclOwnerCancel(handle, token) == AIGPU_CCL_INVALID_HANDLE);
  EXPECT(aigpuCclOwnerFinish(handle, token, pairs, 12, &receipt) == AIGPU_CCL_INVALID_HANDLE);

  const int ids[] = {1, 3, 5, -1, 5, 1, 2, 6, -1, -1, -1, -1};
  double root = metric == AIGPU_CCL_OWNER_COSINE ? sqrt(2.0) : 1.0;
  const double values[] = {1, 0, -1 / root, -INFINITY, 1 / root, 0, 0,
                           metric == AIGPU_CCL_OWNER_COSINE ? -1 : -2};
  for (unsigned int i = 0; i < 12; ++i) {
    EXPECT(pairs[i].row == ids[i]);
    EXPECT(pairs[i].score == (i < 8 ? values[i] : -INFINITY));
  }
  EXPECT(receipt.pushes == 3 && receipt.backend == backend);
  EXPECT(receipt.selected == 7 && receipt.sentinels == 5);
  EXPECT(receipt.considered == 7 && receipt.filtered == 11);
  EXPECT(receipt.products == 14 && !receipt.replacements);
  EXPECT(receipt.norm_products == (metric == AIGPU_CCL_OWNER_COSINE ? 20u : 0u));
  EXPECT(receipt.upload_bytes == plan.upload_bytes && receipt.download_bytes == plan.download_bytes);
  if (backend == AIGPU_CCL_OWNER_SIMX) {
    EXPECT(receipt.launches == 3 && receipt.issued_threads == 12 && receipt.block_threads == 4);
    EXPECT(receipt.upload_bytes == 6 * 4 + 10 * 4 + 3 * 40 + 12 * 4);
    EXPECT(receipt.download_bytes == 3 * 40 + sizeof(pairs));
  } else {
    EXPECT(!receipt.launches && !receipt.issued_threads && receipt.block_threads == 1);
    EXPECT(!receipt.upload_bytes && !receipt.download_bytes);
  }
  launches += receipt.launches;
}

static void cancellation(aigpuCclOwner handle) {
  aigpuCclOwnerShape shape = {sizeof(shape), AIGPU_CCL_OWNER_DOT, 1, 0, 1, 3, 1, 1,
                              AIGPU_CCL_OWNER_NO_PADDING, 1, 0, 0};
  const float q[] = {0x1p127f, 0x1p-149f, 0x1p127f};
  const float tile[] = {0x1p127f, 0x1p-149f, -0x1p127f};
  aigpuCclOwnerInput input = {q, NULL, NULL, 3, 0, 0};
  aigpuCclOwnerToken token, old;
  aigpuCclOwnerPair pair;
  aigpuCclOwnerReceipt receipt;

  SUCCESS(aigpuCclOwnerBegin(handle, &shape, &input, &old));
  SUCCESS(aigpuCclOwnerCancel(handle, old));
  SUCCESS(aigpuCclOwnerBegin(handle, &shape, &input, &token));
  EXPECT(token != old);
  EXPECT(aigpuCclOwnerPush(handle, old, 0, 1, tile, 3) == AIGPU_CCL_INVALID_HANDLE);
  SUCCESS(aigpuCclOwnerPush(handle, token, 0, 1, tile, 3));
  SUCCESS(aigpuCclOwnerFinish(handle, token, &pair, 1, &receipt));
  EXPECT(pair.row == 0 && pair.score == 0x1p-298);
  launches += receipt.launches;
  shape.padding = 0;
  SUCCESS(aigpuCclOwnerBegin(handle, &shape, &input, &token));
  SUCCESS(aigpuCclOwnerFinish(handle, token, NULL, 0, &receipt));
  EXPECT(!receipt.pushes && !receipt.launches && receipt.filtered == 1);
  EXPECT(!receipt.considered && !receipt.products && !receipt.norm_products);
}

int main(int argc, char** argv) {
  EXPECT(argc == 1 || argc == 2);
  uint32_t backend = argc == 2 ? AIGPU_CCL_OWNER_SIMX : AIGPU_CCL_OWNER_HOST;
  aigpuCclOwnerOptions options;
  aigpuCclOwner handle = 0;
  EXPECT(aigpuCclOwnerVersion() == AIGPU_CCL_OWNER_VERSION);
  EXPECT(aigpuCclOwnerBackends() & backend);
  SUCCESS(aigpuCclOwnerDefaults(AIGPU_CCL_OWNER_SIMX, &options));
  if (argc == 1) {
    EXPECT(aigpuCclOwnerBackends() == AIGPU_CCL_OWNER_HOST);
    EXPECT(aigpuCclOwnerOpen(&options, &handle) == AIGPU_CCL_UNSUPPORTED);
  } else {
    EXPECT(aigpuCclOwnerOpen(&options, &handle) == AIGPU_CCL_INVALID_ARGUMENT);
  }
  EXPECT(!handle);
  SUCCESS(aigpuCclOwnerDefaults(backend, &options));
  if (argc == 2) {
    options.image = argv[1];
    options.block_threads = 4;
  }
  SUCCESS(aigpuCclOwnerOpen(&options, &handle));
  EXPECT(handle != 0);
  if (argc == 2) {
    aigpuCclOwner next = 0;
    EXPECT(aigpuCclOwnerOpen(&options, &next) == AIGPU_CCL_INVALID_ORDER);
    EXPECT(!next);
  }
  scan(handle, backend, AIGPU_CCL_OWNER_DOT);
  scan(handle, backend, AIGPU_CCL_OWNER_COSINE);
  cancellation(handle);
  SUCCESS(aigpuCclOwnerClose(handle));
  EXPECT(aigpuCclOwnerClose(handle) == AIGPU_CCL_INVALID_HANDLE);
  EXPECT(launches == (argc == 1 ? 0u : 7u));
  printf("owner C17 %s: %zu checks, %u launches\n", argc == 1 ? "host" : "SimX", checks, launches);
  return 0;
}
