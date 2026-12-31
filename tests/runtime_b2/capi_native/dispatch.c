// SPDX-License-Identifier: Apache-2.0
#include "cases.h"

enum { WIDTH = 13, ROWS = 3, SLICES = 2, ITEMS = WIDTH * ROWS * SLICES };
typedef uint32_t words[ITEMS];

static aigpuNativeLaunch compute(fixture test, aigpuNativeBuffer x, aigpuNativeBuffer y,
                                 uint32_t scale, uint32_t bias) {
  aigpuNativeBinding uses[] = {
    {x, AIGPU_READ, offsetof(affine, source)},
    {y, AIGPU_WRITE, offsetof(affine, destination)},
    {x, AIGPU_READ, AIGPU_NATIVE_INDIRECT}
  };
  affine fields = {0, 0, WIDTH, ROWS, SLICES, scale, bias, 0};
  aigpuGeometry shape;
  const aigpuDimensions span = {WIDTH, ROWS, SLICES};
  const aigpuDimensions block = {4, 2, 1};
  OK(aigpuNativeGeometryCover(span, block, 0, &shape));
  CHECK(shape.grid.x == 4 && shape.grid.y == 2 && shape.grid.z == 2);
  CHECK(shape.cluster.x == 1 && shape.cluster.y == 1 && shape.cluster.z == 1);
  aigpuOccupancy occupancy;
  OK(aigpuNativeOccupancy(test.device, &shape, &occupancy));
  CHECK(occupancy.threads_per_block == 8 && occupancy.dimensions == 3);
  CHECK(occupancy.grid_blocks == 16 && occupancy.grid_threads == 128);
  aigpuNativeDispatch spec = {test.kernel, shape, &fields, sizeof(fields), uses, COUNT(uses)};
  aigpuNativeLaunch launch;
  uses[1].offset = 0;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeLaunchCreate(&spec, &launch));
  uses[1].offset = 7;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeLaunchCreate(&spec, &launch));
  uses[1].offset = 40;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuNativeLaunchCreate(&spec, &launch));
  uses[1].offset = offsetof(affine, destination);
  spec.geometry.cluster.x = 3;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeLaunchCreate(&spec, &launch));
  spec.geometry = shape;
  OK(aigpuNativeLaunchCreate(&spec, &launch));
  memset(&fields, 0xcc, sizeof(fields));
  aigpuNativeLaunchInfo info;
  OK(aigpuNativeLaunchGetInfo(launch, &info));
  CHECK(info.bindings == 3 && info.bytes == sizeof(fields));
  CHECK(info.geometry.grid.y == shape.grid.y && info.occupancy.grid_threads == occupancy.grid_threads);
  size_t size;
  OK(aigpuNativeLaunchParams(launch, NULL, 0, &size));
  CHECK(size == sizeof(fields));
  OK(aigpuNativeLaunchParams(launch, &fields, sizeof(fields), &size));
  aigpuNativeBufferInfo source, dest;
  OK(aigpuNativeBufferGetInfo(x, &source));
  OK(aigpuNativeBufferGetInfo(y, &dest));
  CHECK(fields.source == source.address && fields.destination == dest.address);
  CHECK(fields.width == WIDTH && fields.rows == ROWS && fields.slices == SLICES);
  CHECK(fields.bias == bias && fields.scale == scale && !fields.reserved);
  return launch;
}

static void verify(const words input, const words output) {
  for (size_t i = 0; i < ITEMS; ++i) {
    const uint32_t expected = ((input[i] * 7 + 3) * 9 + 17) * 13 + 5;
    CHECK(expected == output[i]);
  }
}

void check_dispatch(fixture test) {
  words data, result;
  for (size_t i = 0; i < ITEMS; ++i) {
    data[i] = (uint32_t)i * UINT32_C(0x3ec59497) + 1;
  }
  aigpuNativeBuffer x = device_buffer(test, sizeof(data));
  aigpuNativeBuffer y = device_buffer(test, sizeof(data));
  aigpuNativeLaunch first = compute(test, x, y, 7, 3);
  aigpuNativeLaunch chain[] = {compute(test, y, x, 9, 17), compute(test, x, y, 13, 5)};
  aigpuNativeBatch batch;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuNativeBatchCreate(33, chain, &batch));
  OK(aigpuNativeBatchCreate(2, chain, &batch));
  DROP(chain[0]);
  DROP(chain[1]);
  size_t count, bytes;
  OK(aigpuNativeBatchSize(batch, &count, &bytes));
  CHECK(count == 2 && bytes == 2 * sizeof(affine));
  aigpuNativeLaunch selected;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuNativeBatchLaunch(batch, 2, &selected));
  OK(aigpuNativeBatchLaunch(batch, 1, &selected));
  affine fields;
  OK(aigpuNativeLaunchParams(selected, &fields, sizeof(fields), &bytes));
  CHECK(fields.bias == 5 && fields.scale == 13);
  DROP(selected);

  aigpuNativeRegion src = full(x), dst = full(y);
  aigpuNativeEvent writer, launched, finished;
  OK(aigpuNativeQueueWrite(test.queue, &src, data, sizeof(data), 0, NULL, &writer));
  OK(aigpuNativeQueueLaunch(test.queue, first, 1, &writer, &launched));
  OK(aigpuNativeQueueBatch(test.queue, batch, 1, &launched, &finished));
  DROP(writer);
  DROP(launched);
  download(test.queue, y, result, sizeof(result), 1, &finished);
  DROP(finished);
  verify(data, result);

  aigpuBuffer staging = allocate(test.ctx, sizeof(data));
  aigpuNativeBuffer output = device_buffer(test, sizeof(data));
  aigpuNativeRegion out = full(output);
  aigpuCommand work[7];
  const uint32_t fill = UINT32_MAX;
  OK(aigpuNativeFillCommand(test.bridge, output, &fill, sizeof(fill), &work[0]));
  OK(aigpuNativeUploadCommand(test.bridge, &src, staging, &work[1]));
  OK(aigpuNativeLaunchCommand(test.bridge, first, &work[2]));
  OK(aigpuNativeBatchCommand(test.bridge, batch, &work[3]));
  OK(aigpuNativeCopyCommand(test.bridge, &out, &dst, &work[4]));
  OK(aigpuNativeBarrierCommand(test.bridge, &work[5]));
  OK(aigpuNativeDownloadCommand(test.bridge, staging, &out, &work[6]));
  DROP(output);
  DROP(first);
  DROP(batch);
  DROP(x);
  DROP(y);
  aigpuCapture capture;
  aigpuGraph graph;
  aigpuGraphExec plan;
  OK(aigpuCaptureBegin(test.lane, &capture));
  for (size_t i = 0; i < COUNT(work); ++i) {
    aigpuNode node;
    OK(aigpuCaptureSubmit(capture, test.lane, work[i], &node));
    DROP(node);
    DROP(work[i]);
  }
  OK(aigpuCaptureFinish(capture, &graph));
  DROP(capture);
  OK(aigpuGraphInstantiate(graph, NULL, &plan));
  DROP(graph);
  for (size_t i = 0; i < 3; ++i) {
    data[i] += 19;
    upload(test.lane, staging, data, sizeof(data));
    aigpuGraphRun run;
    aigpuTicket ticket;
    OK(aigpuGraphLaunch(plan, test.lane, 0, NULL, &run));
    OK(aigpuGraphRunCompletion(run, &ticket));
    complete(ticket);
    DROP(run);
    readback(test.lane, staging, result, sizeof(result));
    verify(data, result);
  }
  DROP(plan);
  DROP(staging);
}
