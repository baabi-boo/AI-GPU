// SPDX-License-Identifier: Apache-2.0
#include "aigpu_quant/device.hpp"
#include "vx_fixture.hpp"

#include <algorithm>
#include <vector>

using namespace aigpu::kernels;
using namespace aigpu::quant;

namespace {

void trial(const fixture::Device& device, Specification spec, Layout dense_order, Layout output_order) {
  Shape shape{11, 35, output_order, spec};
  Capacity sizes;
  REQUIRE(storage_for(shape, sizes) == Status::ok);
  uint32_t leading = dense_order == Layout::row_major ? 38 : 13;
  size_t count = leading * (dense_order == Layout::row_major ? shape.rows : shape.cols);
  std::vector<float> input(count, -16);
  Matrix<float> source{{input.data(), count}, shape.rows, shape.cols, leading, dense_order};
  for (size_t row = 0; row < shape.rows; ++row) {
    for (size_t col = 0; col < shape.cols; ++col) {
      source(row, col) = (static_cast<int>((row * 173 + col * 13) % 511) - 255) * 0.0625f;
    }
  }
  std::vector<uint8_t> bytes(sizes.data_bytes);
  std::vector<uint8_t> scales(sizes.scale_bytes);
  Output output{shape, {bytes.data(), bytes.size()}, {scales.data(), scales.size()}};
  REQUIRE(quantize(source.read_only(), output).status == Status::ok);
  fixture::Buffer<float> dense(device, count);
  fixture::Buffer<uint8_t> packed(device, bytes.size());
  fixture::Buffer<uint8_t> scale(device, scales.size());
  fixture::Buffer<uint32_t> reports(device, 2 * VX_CFG_NUM_THREADS);
  Dispatch dispatch{reports.location(), 2, VX_CFG_NUM_THREADS};
  Conversion args{dispatch, dense.location(), packed.location(), scale.location(),
                  11, 35, leading, spec.tensor_scale, dense_order, output_order, spec.format, spec.scaling};
  REQUIRE(args.check() == Status::ok);
  uint32_t failure = UINT32_MAX;
  auto run = [&](const char* entry, Status expected_status = Status::ok) {
    reports.fill(0);
    device.launch(entry, args, dispatch.blocks, dispatch.lanes);
    auto flags = reports.read();
    Status status = dispatch.collect({flags.data(), flags.size()}, failure);
    if (status != expected_status) {
      std::fprintf(stderr, "%s worker %u: %s\n", entry, failure, describe(status));
    }
    return status;
  };
  dense.write(input);
  packed.fill(0xc7);
  scale.fill(0xae);
  REQUIRE(run("aigpu_quantize") == Status::ok);
  REQUIRE(packed.read() == bytes && scale.read() == scales);
  Reader reader;
  REQUIRE(Reader::open(output.read_only(), reader) == Status::ok);
  std::vector<float> expected(count, -1);
  REQUIRE(reader.unpack({{expected.data(), count}, shape.rows, shape.cols, leading, dense_order}) == Status::ok);
  dense.fill(-1);
  REQUIRE(run("aigpu_dequantize") == Status::ok);
  auto decoded = dense.read();
  for (size_t i = 0; i < count; ++i) {
    REQUIRE(bits_of(decoded[i]) == bits_of(expected[i]));
  }
  if (spec.scaling == Scaling::mx) {
    scales[0] = 255;
    scale.write(scales);
    REQUIRE(run("aigpu_dequantize", Status::nonfinite) == Status::nonfinite && failure == 0);
  }
}

} // namespace

int main() {
  fixture::Device device;
  trial(device, {Format::e2m1, Scaling::mx}, Layout::row_major, Layout::column_major);
  trial(device, {Format::e3m2, Scaling::mx}, Layout::column_major, Layout::row_major);
  trial(device, {Format::e4m3fn, Scaling::mx}, Layout::row_major, Layout::row_major);
  trial(device, {Format::e2m1, Scaling::nvfp4, 0.5f}, Layout::row_major, Layout::column_major);
  trial(device, {Format::bf16}, Layout::column_major, Layout::column_major);
  trial(device, {Format::i8}, Layout::row_major, Layout::row_major);
  return check::done("quant device");
}
