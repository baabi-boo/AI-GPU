// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/mlp.hpp>
#include <aigpu/ccl/resident.hpp>

namespace aigpu::ccl::mlp {

namespace native = b2::native;

struct DeviceLimits {
  std::uint32_t max_blocks = 32;
  resident::Options reduction{};
  /// Requested device storage before heap rounding, including the
  /// local frame, control records, staging, collective and output.
  std::size_t bytes = 512 * 1024 * 1024;
};

struct Workspace {
  std::size_t frame;
  std::size_t reports;
  std::size_t outgoing;
  std::size_t reduction;
  std::size_t private_results;
  std::size_t total;
};

/// Verified completions for the FFN sequence only. Includes one status
/// word and one metrics record per launched worker. Upload and download
/// byte counts exclude kernel arguments and application result reads.
struct Dispatch {
  std::size_t launches = 0;
  std::size_t workers = 0;
  std::size_t stores = 0;
  std::size_t upload_bytes = 0;
  std::size_t download_bytes = 0;
  std::size_t copied_bytes = 0;
  std::size_t underflows = 0;
  std::size_t zeros = 0;
  float peak = 0;
};

/// Slices share private output leases. The next execution never
/// overwrites a previously returned tensor. Empty operands have no
/// allocation. Every nonempty slice is ready for use on return.
struct ResidentResult {
  native::Buffer output;
  std::array<native::Buffer, AIGPU_FFN_COUNT> gradients;
  Report report;
  Dispatch dispatch;
  resident::Counters collective;

  /// Explicit readback of all local results. Finish any intervening
  /// device writes first.
  Outputs read(native::Queue queue) const;
};

/// Prepared, process-local device rank. The trusted module must contain
/// the FFN and resident collective entry tables. Use one externally
/// ordered queue and a dedicated communicator. Copies share scratch
/// and reject concurrent invocation.
class Resident final {
public:
  static Resident prepare(Model model, Rank rank, native::Module module, native::PagePool pool,
                          native::Queue queue, DeviceLimits limits = {});

  Model model() const;
  Rank rank() const;
  Workspace workspace() const;
  native::Queue queue() const;

  /// Compare replicated host inputs, upload rank-local arrays, launch
  /// the actual FFN passes and reduce partials on the device. The host
  /// transports the scheduled collective packets. Failures propagate
  /// without substituting host arithmetic.
  ResidentResult run(const transport::Communicator& comm, const Inputs& local,
                     transport::Call call = {}) const;

private:
  struct State;
  explicit Resident(std::shared_ptr<State> state);
  State& checked() const;
  std::shared_ptr<State> state_;
};

} // namespace aigpu::ccl::mlp
