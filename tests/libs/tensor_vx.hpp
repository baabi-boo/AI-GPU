// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tensor_fixture.hpp"
#include "vx_fixture.hpp"

namespace tensor_fixture {

class DeviceTensor {
public:
  Pitched host;

  DeviceTensor(const fixture::Device& device, q::Shape shape)
      : host(shape)
      , data_(device, host.data.size())
      , scales_(device, host.scales.size()) {
    upload();
  }

  t::Tensor tensor(t::Access access = t::Access::input) const {
    t::Tensor descriptor;
    REQUIRE(t::Tensor::bind(host.shape, data_.location(), scales_.location(), access,
                            descriptor, host.pitch, host.scale_pitch) == Status::ok);
    return descriptor;
  }

  t::Tensor output() const {
    return tensor(t::Access::writable);
  }

  std::vector<float> fill(const std::vector<float>& source) {
    auto values = host.fill(source);
    upload();
    return values;
  }

  void upload() const {
    data_.write(host.data);
    scales_.write(host.scales);
  }

  void download() {
    host.data = data_.read();
    host.scales = scales_.read();
  }

  void expect(const std::vector<float>& values, double atol = 0, double rtol = 0) {
    download();
    host.expect(values, atol, rtol);
  }

private:
  fixture::Buffer<uint8_t> data_;
  fixture::Buffer<uint8_t> scales_;
};

template <typename Operation>
t::Metrics launch(const fixture::Device& device, const char* name, const Operation& operation,
                  uint32_t blocks = 1, uint32_t lanes = VX_CFG_NUM_THREADS,
                  Status expected = Status::ok) {
  uint32_t workers = blocks * lanes;
  fixture::Buffer<uint32_t> flags(device, workers);
  fixture::Buffer<t::Metrics> metrics(device, workers);
  t::Launch<Operation> args{{flags.location(), blocks, lanes}, metrics.location(), operation};
  REQUIRE(args.check() == Status::ok);
  flags.fill(0);
  metrics.fill({});
  device.launch(name, args, blocks, lanes);
  auto reports = flags.read();
  auto entries = metrics.read();
  uint32_t failed = workers;
  t::Metrics total;
  Status status = args.collect({reports.data(), reports.size()}, {entries.data(), entries.size()},
                               failed, total);
  if (status != expected) {
    std::fprintf(stderr, "%s worker %u: %s, expected %s\n", name, failed,
                 describe(status), describe(expected));
  }
  REQUIRE(status == expected);
  REQUIRE((status == Status::ok) == (failed == workers));
  if (status == Status::ok) {
    REQUIRE(total.elements == operation.elements());
  }
  return total;
}

} // namespace tensor_fixture
