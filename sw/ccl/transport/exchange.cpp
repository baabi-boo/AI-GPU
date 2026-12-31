// SPDX-License-Identifier: Apache-2.0
#include "protocol.hpp"

namespace aigpu::ccl::transport::internal {
namespace {

struct Completion {
  std::size_t sends = 0;
  std::size_t receives = 0;
  std::uint64_t sent_bytes = 0;
  std::uint64_t received_bytes = 0;
  std::size_t combined = 0;
  std::size_t saturated = 0;
};

constexpr std::size_t local_record = 6 * 8;
constexpr std::size_t global_record = 4 * 8;

Bytes serialize(const Completion& item) {
  Encoder writer(local_record);
  writer.u64(item.sends);
  writer.u64(item.receives);
  writer.u64(item.sent_bytes);
  writer.u64(item.received_bytes);
  writer.u64(item.combined);
  writer.u64(item.saturated);
  return std::move(writer).finish();
}

Completion read_local(const Bytes& bytes) {
  Decoder reader(bytes);
  Completion item{reader.extent(), reader.extent(), reader.u64(), reader.u64(),
                  reader.extent(), reader.extent()};
  reader.finish();
  return item;
}

Bytes serialize(const Statistics& totals) {
  Encoder writer(global_record);
  writer.u64(totals.transfers);
  writer.u64(totals.combined_elements);
  writer.u64(totals.saturated_elements);
  writer.u64(totals.payload_bytes);
  return std::move(writer).finish();
}

Statistics read_global(const Bytes& bytes) {
  Decoder reader(bytes);
  Statistics totals{reader.extent(), reader.extent(), reader.extent(), reader.u64()};
  reader.finish();
  return totals;
}

} // namespace

class Exchange final {
public:
  Exchange(Transaction& transaction, const Program& program)
      : transaction_(transaction)
      , program_(program.checked())
      , plan_(program_.tensor.plan())
      , rank_(transaction.rank()) {
    const auto& limits = transaction_.limits();
    require(plan_.layout().ranks() == transaction_.size(), Code::invalid_rank,
            "communicator and plan have different sizes");
    require(program.agreement_bytes() <= limits.agreement_bytes, Code::resource_limit,
            "plan manifest exceeds the collective session budget");
    require(program.largest_packet() <= limits.packet_bytes, Code::resource_limit,
            "collective packet exceeds the session budget");
  }

  Outcome run(Input input) {
    transaction_.checkpoint();
    auto participant = Participant::begin(program_.tensor, rank_, input);
    transaction_.initialize();
    agree();
    auto local = execute(participant);
    completed_.saturated = local.saturated;
    completed_.sent_bytes = transaction_.traffic().sent_payload;
    completed_.received_bytes = transaction_.traffic().received_payload;
    const auto totals = decide();
    return {std::move(local), totals, transaction_.finish()};
  }

private:
  void agree() {
    const auto& manifest = program_.manifest;
    if (rank_) {
      transaction_.send(0, Message::manifest, view(manifest));
      transaction_.receive(0, Message::start);
      return;
    }
    for (Rank peer = 1; peer < transaction_.size(); ++peer) {
      auto incoming = transaction_.variable(peer, Message::manifest, transaction_.limits().agreement_bytes);
      require(incoming == manifest, Code::invalid_order, "collective tensor plans do not agree");
    }
    for (Rank peer = 1; peer < transaction_.size(); ++peer) {
      transaction_.send(peer, Message::start);
    }
  }

  Result execute(Participant& participant) {
    Bytes packet;
    // Each rank follows the same increasing global event order. The
    // least unfinished event can always make progress at both ends,
    // even when a transfer is larger than the socket send buffer.
    while (!participant.ready()) {
      transaction_.checkpoint();
      const auto event = participant.next();
      const auto& transfer = plan_.transfers()[event];
      const auto& segment = plan_.segments()[transfer.segment];
      if (rank_ == transfer.source) {
        auto payload = participant.send(event);
        transaction_.send(transfer.destination, Message::data, payload, event);
        ++completed_.sends;
      } else {
        transaction_.packet(transfer.source, packet, segment.wire_bytes, event);
        participant.receive(event, view(packet));
        ++completed_.receives;
        if (transfer.action == Action::combine) {
          completed_.combined = detail::add(completed_.combined, segment.extent.elements);
        }
      }
    }
    transaction_.checkpoint();
    return participant.finish();
  }

  std::size_t saturation_limit(std::size_t bytes) const {
    const auto& request = program_.tensor.request();
    if (!reduces(request.operation) || request.overflow == Overflow::reject) {
      return 0;
    }
    return bytes / element_bytes(request.type);
  }

  void check(Rank peer, const Completion& progress) const {
    const auto& expected = plan_.local(peer).stats;
    require(progress.sends == expected.sends && progress.receives == expected.receives
            && progress.sent_bytes == expected.sent_bytes
            && progress.received_bytes == expected.received_bytes
            && progress.combined == program_.combined[peer], Code::corrupt_message,
            "rank completion does not match collective schedule");
    require(progress.saturated <= saturation_limit(plan_.layout().at(peer).output_bytes),
            Code::corrupt_message, "invalid number of local saturations");
  }

  void check(const Statistics& totals) const {
    const auto& expected = plan_.estimate();
    require(totals.transfers == expected.transfers && totals.payload_bytes == expected.payload_bytes
            && totals.combined_elements == program_.combined_total, Code::corrupt_message,
            "aggregate completion does not match collective schedule");
    require(totals.saturated_elements >= completed_.saturated
            && totals.saturated_elements <= saturation_limit(plan_.layout().output_bytes()),
            Code::corrupt_message, "invalid number of aggregate saturations");
  }

  Statistics decide() {
    check(rank_, completed_);
    if (rank_) {
      const auto packet = serialize(completed_);
      transaction_.send(0, Message::ready, view(packet));
      auto totals = read_global(transaction_.receive(0, Message::commit, global_record));
      check(totals);
      return totals;
    }
    Statistics totals{completed_.sends, completed_.combined, completed_.saturated,
                      completed_.sent_bytes};
    for (Rank peer = 1; peer < transaction_.size(); ++peer) {
      const auto item = read_local(transaction_.receive(peer, Message::ready, local_record));
      check(peer, item);
      totals.transfers = detail::add(totals.transfers, item.sends);
      totals.combined_elements = detail::add(totals.combined_elements, item.combined);
      totals.saturated_elements = detail::add(totals.saturated_elements, item.saturated);
      totals.payload_bytes = detail::add(totals.payload_bytes, item.sent_bytes);
    }
    check(totals);
    const auto decision = serialize(totals);
    for (Rank peer = 1; peer < transaction_.size(); ++peer) {
      transaction_.send(peer, Message::commit, view(decision));
    }
    return totals;
  }

  Transaction& transaction_;
  const ProgramData& program_;
  const Plan& plan_;
  const Rank rank_;
  Completion completed_;
};

} // namespace aigpu::ccl::transport::internal

namespace aigpu::ccl::transport {

Outcome Communicator::execute(const Program& program, Input input, Call call) const {
  internal::Transaction transaction(checked(), call, internal::OperationKind::execute);
  return internal::Exchange(transaction, program).run(input);
}

Outcome Communicator::execute(const TensorPlan& plan, Input input, Call call) const {
  internal::Transaction transaction(checked(), call, internal::OperationKind::execute);
  const auto program = Program::prepare(plan, transaction.limits().agreement_bytes);
  return internal::Exchange(transaction, program).run(input);
}

} // namespace aigpu::ccl::transport
