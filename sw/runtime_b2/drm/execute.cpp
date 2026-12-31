// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"

namespace aigpu::b2::drm {
namespace {

// One execution holds the lease mutex from validation through teardown.
// There is no implicit thread driving these queues. All lanes are staged
// and sealed before the first STEP can retire a command.
class Execution {
public:
  Execution(const impl::ProgramState& program, Budget budget)
    : program_(program), lease_(*program.lease), budget_(budget), queues_(program.lanes.size()) {
    report_.lanes.resize(program_.lanes.size());
    for (std::size_t i = 0; i < program_.lanes.size(); ++i) {
      report_.lanes[i].lane = program_.lanes[i].index;
      report_.lanes[i].commands = program_.lanes[i].commands;
    }
  }

  ~Execution() {
    cleanup();
  }

  Execution(const Execution&) = delete;
  Execution& operator=(const Execution&) = delete;

  Report run() {
    impl::accumulate(lease_.stats.programs);
    report_.status = prepare();
    if (!report_.status) {
      report_.status = step();
    }
    collect();
    cleanup();
    auto& stats = lease_.stats;
    impl::accumulate(stats.sweeps, report_.sweeps);
    impl::accumulate(stats.attempts, report_.attempts);
    impl::accumulate(stats.retired, report_.completed);
    if (report_.status) {
      impl::accumulate(stats.failures);
    }
    return std::move(report_);
  }

private:
  int prepare() {
    drm_aigpu_memory memory{};
    int status = ag_memory_info(lease_.api(), lease_.id(), &memory);
    if (status) {
      return status;
    }
    const auto expected = program_.cost.lanes;
    if ((lease_.context.reservation.queues & expected) != expected) {
      return -EACCES;
    }
    report_.revision = memory.revision;
    for (const auto& guard : program_.guards) {
      drm_aigpu_bo object{};
      status = ag_buffer_info(lease_.api(), lease_.id(), guard.object->handle, &object);
      if (status) {
        return status;
      }
      if (object.version != guard.version) {
        return -ESTALE;
      }
    }
    for (std::size_t i = 0; i < queues_.size(); ++i) {
      status = stage(i);
      if (status) {
        return status;
      }
    }
    for (const auto& queue : queues_) {
      status = ag_ring(lease_.api(), &queue, 0);
      if (!status) {
        status = ag_queue_drain(lease_.api(), lease_.id(), queue.queue);
      }
      if (status) {
        return status;
      }
    }
    return 0;
  }

  int stage(std::size_t index) {
    const auto& lane = program_.lanes[index];
    auto& tail = queues_[index];
    drm_aigpu_queue queue{};
    int status = ag_queue_new(lease_.api(), lease_.id(), lane.index, lane.capacity, &queue);
    if (status) {
      return status;
    }
    tail = {lease_.id(), queue.queue, 0};
    for (const auto& batch : lane.batches) {
      ag_submission request{tail.context, tail.queue, report_.revision, tail.sequence,
                            budget_.cookie, 0};
      status = ag_submit_batch(lease_.api(), &request, &batch, &tail);
      if (status) {
        return status;
      }
    }
    return tail.sequence == lane.commands ? 0 : -EPROTO;
  }

  int failure(std::uint64_t failed) const {
    for (std::size_t i = 0; i < queues_.size(); ++i) {
      if (failed & (1ULL << program_.lanes[i].index)) {
        drm_aigpu_queue queue{};
        int status = ag_queue_info(lease_.api(), lease_.id(), queues_[i].queue, &queue);
        if (status) {
          return status;
        }
        return queue.error ? queue.error : -EPROTO;
      }
    }
    return -EPROTO;
  }

  int step() {
    while (report_.sweeps < budget_.sweeps) {
      drm_aigpu_step sweep{};
      int status = ag_step(lease_.api(), lease_.id(), DRM_AIGPU_STEP_MAX, &sweep);
      if (status) {
        return status;
      }
      ++report_.sweeps;
      report_.attempts += sweep.attempted;
      report_.completed += sweep.moved;
      report_.read_bytes += sweep.read_bytes;
      report_.written_bytes += sweep.written_bytes;
      const auto active = sweep.ready | sweep.faulted | sweep.waiting;
      const auto lanes = program_.cost.lanes;
      if (sweep.staged || ((active | sweep.serviced | sweep.failed) & ~lanes)
          || report_.completed > program_.cost.commands) {
        return -EPROTO;
      }
      if (sweep.failed) {
        return failure(sweep.failed);
      }
      if (!active) {
        return report_.completed == program_.cost.commands ? 0 : -EPROTO;
      }
      if (sweep.faulted) {
        if (lease_.policy == FaultPolicy::manual) {
          return -EAGAIN;
        }
        if (report_.faults >= budget_.faults) {
          return -ETIMEDOUT;
        }
        status = lease_.service();
        if (status) {
          return status;
        }
        ++report_.faults;
      } else if (!sweep.moved) {
        // A full sweep considers all 64 possible heads. With no page
        // service or external issuer, an unsatisfied wait cannot change.
        return sweep.waiting ? -EINPROGRESS : -EPROTO;
      }
    }
    return -ETIMEDOUT;
  }

  int snapshot(std::size_t index) {
    auto& lane = report_.lanes[index];
    const auto& tail = queues_[index];
    drm_aigpu_queue info{};
    int status = ag_queue_info(lease_.api(), lease_.id(), tail.queue, &info);
    if (status) {
      return status;
    }
    if (info.lane != lane.lane || info.submitted != tail.sequence) {
      return -EPROTO;
    }
    lane.attempts = info.attempts;
    lane.completed = info.completed;
    lane.waits = info.waits;
    lane.misses = info.misses;
    lane.read_bytes = info.read_bytes;
    lane.written_bytes = info.written_bytes;
    lane.error = info.error;
    if (info.completed < info.submitted) {
      drm_aigpu_inspect head{};
      ag_ticket pending{tail.context, tail.queue, info.completed + 1};
      status = ag_inspect(lease_.api(), &pending, &head);
      if (status) {
        return status;
      }
      if (head.cookie != budget_.cookie || head.revision != report_.revision) {
        return -EPROTO;
      }
      lane.head = head;
    }
    return 0;
  }

  void collect() {
    std::uint64_t attempts = 0;
    std::uint64_t completed = 0;
    std::uint64_t read = 0;
    std::uint64_t written = 0;
    for (std::size_t i = 0; i < queues_.size(); ++i) {
      if (!queues_[i].queue) {
        continue;
      }
      int status = snapshot(i);
      if (status && !report_.status) {
        report_.status = status;
      }
      const auto& lane = report_.lanes[i];
      attempts += lane.attempts;
      completed += lane.completed;
      read += lane.read_bytes;
      written += lane.written_bytes;
    }
    if (!report_.status && (attempts != report_.attempts || completed != report_.completed
        || read != report_.read_bytes || written != report_.written_bytes
        || read < program_.cost.read_bytes || written != program_.cost.written_bytes)) {
      report_.status = -EPROTO;
    }
  }

  void cleanup() {
    for (auto& tail : queues_) {
      if (!tail.queue) {
        continue;
      }
      // ABORT is idempotent on closed and failed queues. Preserve the
      // earliest failure even if later cleanup also observes a lost lease.
      int status = ag_queue_abort(lease_.api(), lease_.id(), tail.queue);
      int released = ag_queue_delete(lease_.api(), lease_.id(), tail.queue);
      if (!status) {
        status = released;
      }
      if (status && !report_.status) {
        report_.status = status;
      }
      lease_.file->reclaimed(&Cleanup::queues, status);
      tail.queue = 0;
    }
  }

  const impl::ProgramState& program_;
  impl::LeaseState& lease_;
  Budget budget_;
  std::vector<ag_ticket> queues_;
  Report report_;
};

} // namespace

namespace impl {

Report execute_locked(const ProgramState& program, Budget budget) {
  Execution execution(program, budget);
  return execution.run();
}

} // namespace impl

Report Program::run(Budget budget) const {
  impl::validate_budget(budget);
  const auto& state = *impl::Access::state(*this);
  impl::Lock lock(state.lease->mutex);
  return impl::execute_locked(state, budget);
}

} // namespace aigpu::b2::drm
