// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "projection.hpp"
#include <aigpu/ccl/resident.hpp>

namespace aigpu::ccl::resident::detail {

struct Scratch {
  native::Buffer arena;
  native::Buffer incoming;
  native::Buffer pack;
  native::Buffer publish;
  native::Buffer reports;
  std::uint32_t stamp = 0;
  bool initialized = false;
};

class Execution final : public transport::PacketDriver {
public:
  Execution(Scratch& scratch, const RankPlan& plan, native::Queue queue,
            const native::Kernel& kernel,
            const native::PagePool& pool, native::Buffer input, const native::WaitList& after);

  void provision();
  void begin(const TensorPlan& tensor, Rank rank) override;
  Input send(std::size_t event) override;
  void receive(std::size_t event, Input packet) override;
  std::size_t finish() override;
  Result result(const transport::Receipt& receipt);

private:
  void check_device();
  void allocate();
  void upload(const native::Buffer& destination, const void* data);
  Bytes download(const native::Buffer& source);
  native::Buffer packet(std::size_t event) const;
  void dispatch(const native::Launch& launch);
  std::size_t run(abi::Phase phase, const native::Buffer& source,
                  const native::Buffer& destination, std::size_t elements);

  Scratch& scratch_;
  const Projection& plan_;
  native::Queue queue_;
  const native::Kernel& kernel_;
  const native::PagePool& pool_;
  native::Buffer input_;
  const native::WaitList& after_;
  native::Buffer output_;
  Work expected_;
  Counters counters_{};
  std::uint32_t threads_ = 0;
  std::size_t staging_ = 0;
  Bytes outgoing_;
};

} // namespace aigpu::ccl::resident::detail
