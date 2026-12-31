// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cstring>

namespace aigpu::b2 {

const char* name(Code code) noexcept {
  switch (code) {
  case Code::success:
    return "success";
  case Code::pending:
    return "pending";
  case Code::timeout:
    return "timeout";
  case Code::invalid_argument:
    return "invalid_argument";
  case Code::out_of_range:
    return "out_of_range";
  case Code::invalid_handle:
    return "invalid_handle";
  case Code::wrong_context:
    return "wrong_context";
  case Code::out_of_memory:
    return "out_of_memory";
  case Code::queue_full:
    return "queue_full";
  case Code::busy:
    return "busy";
  case Code::closed:
    return "closed";
  case Code::retired:
    return "retired";
  case Code::cancelled:
    return "cancelled";
  case Code::dependency_failed:
    return "dependency_failed";
  case Code::would_deadlock:
    return "would_deadlock";
  case Code::callback_failed:
    return "callback_failed";
  case Code::not_supported:
    return "not_supported";
  case Code::io_error:
    return "io_error";
  case Code::backend_error:
    return "backend_error";
  case Code::malformed_data:
    return "malformed_data";
  case Code::internal_error:
    return "internal_error";
  case Code::unmapped:
    return "unmapped";
  case Code::access_denied:
    return "access_denied";
  }
  return "unknown";
}

const char* name(Kind kind) noexcept {
  switch (kind) {
  case Kind::marker:
    return "marker";
  case Kind::upload:
    return "upload";
  case Kind::download:
    return "download";
  case Kind::copy:
    return "copy";
  case Kind::fill:
    return "fill";
  case Kind::host:
    return "host";
  case Kind::retire:
    return "retire";
  case Kind::tensor_copy:
    return "tensor_copy";
  case Kind::tensor_fill:
    return "tensor_fill";
  case Kind::tensor_gather:
    return "tensor_gather";
  case Kind::tensor_scatter:
    return "tensor_scatter";
  case Kind::tensor_pad:
    return "tensor_pad";
  case Kind::tensor_join:
    return "tensor_join";
  case Kind::tensor_split:
    return "tensor_split";
  case Kind::vm_edit:
    return "vm_edit";
  case Kind::vm_release:
    return "vm_release";
  case Kind::vm_fill:
    return "vm_fill";
  case Kind::vm_copy:
    return "vm_copy";
  case Kind::vm_host:
    return "vm_host";
  case Kind::managed_access:
    return "managed_access";
  case Kind::managed_advise:
    return "managed_advise";
  case Kind::managed_prefetch:
    return "managed_prefetch";
  case Kind::managed_flush:
    return "managed_flush";
  case Kind::native_upload:
    return "native_upload";
  case Kind::native_download:
    return "native_download";
  case Kind::native_copy:
    return "native_copy";
  case Kind::native_fill:
    return "native_fill";
  case Kind::native_launch:
    return "native_launch";
  case Kind::native_batch:
    return "native_batch";
  case Kind::native_barrier:
    return "native_barrier";
  case Kind::native_client:
    return "native_client";
  case Kind::native_pipeline:
    return "native_pipeline";
  case Kind::decompress:
    return "decompress";
  }
  return "unknown";
}

Error::Error(Code code, const std::string& description)
    : std::runtime_error(description)
    , code_(code) {}

Code Error::code() const noexcept {
  return code_;
}

namespace detail {

[[noreturn]] void fail(Code code, const char* reason) {
  throw Error(code, reason);
}

bool conflicts(const std::vector<Use>& left, const std::vector<Use>& right) noexcept {
  for (const auto& use : left) {
    for (const auto& other : right) {
      if (conflicts(use, other)) {
        return true;
      }
    }
  }
  return false;
}

Transfer::Transfer(Mode mode, std::size_t size)
    : mode(mode)
    , bytes(size) {}

Transfer::Transfer(const Use& use)
    : Transfer(use.mode, use.buffer.size()) {
  if (use.mode != Mode::write) {
    std::memcpy(bytes.data(), data(use.buffer), bytes.size());
  }
}

void Transfer::commit(const Buffer& destination) noexcept {
  if (mode != Mode::read) {
    std::memcpy(data(destination), bytes.data(), bytes.size());
  }
}

Definition::Definition(Kind kind, std::string label, std::vector<Use> uses,
                       HostFunction function, AliasPolicy policy,
                       DomainUse domain, std::vector<DynamicUse> dynamic)
    : kind(kind)
    , label(std::move(label))
    , uses(std::move(uses))
    , function(std::move(function))
    , domain(std::move(domain))
    , dynamic(std::move(dynamic)) {
  require(!this->label.empty() && this->label.size() <= 256
          && this->label.find('\0') == std::string::npos,
          Code::invalid_argument, "command labels require 1 to 256 non-NUL bytes");
  require(this->uses.size() <= 1024 && this->dynamic.size() <= 1024 - this->uses.size(),
          Code::out_of_range, "too many command arguments");
  require(kind == Kind::retire || static_cast<bool>(this->function), Code::invalid_argument, "missing host function");
  auto account = [&](std::size_t bytes, Mode mode, bool staged = true) {
    require(mode == Mode::read || mode == Mode::write || mode == Mode::read_write,
            Code::invalid_argument, "invalid access mode");
    if (staged) {
      staging_bytes = checked_add(staging_bytes, bytes);
    }
    if (mode != Mode::write) {
      read_bytes = checked_add(read_bytes, bytes);
    }
    if (mode != Mode::read) {
      write_bytes = checked_add(write_bytes, bytes);
    }
  };
  for (const auto& use : this->dynamic) {
    account(use.size, use.mode, use.staged);
  }
  for (std::size_t i = 0; i < this->uses.size(); ++i) {
    const Use& use = this->uses[i];
    require(Access::owner(use.buffer) != nullptr, Code::invalid_handle, "empty command argument");
    require(use.buffer.active(), Code::retired, "retired command argument");
    for (std::size_t j = 0; j < i; ++j) {
      const auto& other = this->uses[j];
      const bool snapshot = policy == AliasPolicy::snapshot_inputs
                         && (use.mode == Mode::read || other.mode == Mode::read);
      require(snapshot || !conflicts(other, use),
              Code::invalid_argument, "writable command arguments overlap");
    }
    if (kind != Kind::retire) {
      account(use.buffer.size(), use.mode);
    }
  }
}

void Definition::execute() const {
  std::vector<Transfer> transfers;
  transfers.reserve(uses.size());
  for (const auto& use : uses) {
    transfers.emplace_back(use);
  }
  Arguments arguments(transfers);
  function(arguments);
  // No destination is published before all allocations and fallible work finish.
  for (std::size_t i = 0; i < transfers.size(); ++i) {
    transfers[i].commit(uses[i].buffer);
  }
}

Command Access::command(Kind kind, std::string label, std::vector<Use> uses,
                        HostFunction function, AliasPolicy policy) {
  return Command(std::make_shared<Definition>(kind, std::move(label),
                                             std::move(uses), std::move(function), policy));
}

Command Access::controlled(Kind kind, std::string label, std::vector<Use> uses,
                           HostFunction function, DomainUse domain,
                           std::vector<DynamicUse> dynamic) {
  require(domain.owner != nullptr, Code::invalid_handle, "missing command domain");
  return Command(std::make_shared<Definition>(kind, std::move(label), std::move(uses),
                                             std::move(function), AliasPolicy::reject,
                                             std::move(domain), std::move(dynamic)));
}

} // namespace detail

Arguments::Arguments(std::vector<detail::Transfer>& transfers)
    : transfers_(transfers) {}

std::size_t Arguments::count() const noexcept {
  return transfers_.size();
}

detail::Transfer& Arguments::checked(std::size_t index) const {
  detail::require(index < count(), Code::out_of_range, "command argument index");
  return transfers_[index];
}

std::size_t Arguments::size(std::size_t index) const {
  return checked(index).bytes.size();
}

Mode Arguments::mode(std::size_t index) const {
  return checked(index).mode;
}

const std::uint8_t* Arguments::read(std::size_t index) const {
  auto& transfer = checked(index);
  detail::require(transfer.mode != Mode::write, Code::invalid_argument,
                  "cannot read a write-only argument");
  return transfer.bytes.data();
}

std::uint8_t* Arguments::write(std::size_t index) {
  auto& transfer = checked(index);
  detail::require(transfer.mode != Mode::read, Code::invalid_argument,
                  "cannot write a read-only argument");
  return transfer.bytes.data();
}

Command::Command(std::shared_ptr<const detail::Definition> definition)
    : definition_(std::move(definition)) {}

Command Command::marker(std::string label) {
  return detail::Access::command(Kind::marker, std::move(label), {}, [](Arguments&) {});
}

Command Command::upload(Buffer destination, const void* source, std::size_t size) {
  detail::require(detail::Access::owner(destination) != nullptr, Code::invalid_handle, "empty upload handle");
  detail::require(destination.active(), Code::retired, "retired upload handle");
  detail::require(source && size && size == destination.size(),
                  Code::invalid_argument, "upload size or pointer");
  const auto* first = static_cast<const std::uint8_t*>(source);
  std::vector<std::uint8_t> snapshot(first, first + size);
  return detail::Access::command(Kind::upload, "upload", {{std::move(destination), Mode::write}},
                                 [snapshot = std::move(snapshot)](Arguments& args) {
    std::memcpy(args.write(0), snapshot.data(), snapshot.size());
  });
}

Command Command::copy(Buffer destination, Buffer source) {
  detail::require(destination.size() == source.size(),
                  Code::invalid_argument, "copy requires equally sized ranges");
  return detail::Access::command(Kind::copy, "copy",
                                 {{std::move(destination), Mode::write},
                                  {std::move(source), Mode::read}}, [](Arguments& args) {
    std::memcpy(args.write(0), args.read(1), args.size(0));
  });
}

Command Command::fill(Buffer destination, std::uint8_t byte) {
  return detail::Access::command(Kind::fill, "fill", {{std::move(destination), Mode::write}},
                                 [byte](Arguments& args) {
    std::memset(args.write(0), byte, args.size(0));
  });
}

Command Command::fill(Buffer destination, const void* pattern, std::size_t size) {
  detail::require(pattern && size > 0 && size <= 128 && (size & (size - 1)) == 0,
                  Code::invalid_argument, "fill pattern requires 1 to 128 power-of-two bytes");
  detail::require(destination.size() % size == 0,
                  Code::invalid_argument, "partial pattern at end of fill");
  const auto* first = static_cast<const std::uint8_t*>(pattern);
  std::vector<std::uint8_t> bytes(first, first + size);
  return detail::Access::command(Kind::fill, "pattern fill", {{std::move(destination), Mode::write}},
                                 [bytes = std::move(bytes)](Arguments& args) {
    auto* destination = args.write(0);
    std::size_t written = bytes.size();
    std::memcpy(destination, bytes.data(), written);
    const auto total = args.size(0);
    while (written < total) {
      const auto chunk = std::min(written, total - written);
      std::memcpy(destination + written, destination, chunk);
      written += chunk;
    }
  });
}

Command Command::host(std::string label, std::vector<Use> uses, HostFunction function) {
  return detail::Access::command(Kind::host, std::move(label), std::move(uses),
                                 std::move(function));
}

Kind Command::kind() const {
  return detail::Access::definition(*this)->kind;
}

const std::string& Command::label() const {
  return detail::Access::definition(*this)->label;
}

const std::vector<Use>& Command::uses() const {
  return detail::Access::definition(*this)->uses;
}

Readback::Readback(Ticket ticket, std::shared_ptr<std::vector<std::uint8_t>> data)
    : ticket_(std::move(ticket))
    , data_(std::move(data)) {}

const Ticket& Readback::ticket() const noexcept {
  return ticket_;
}

const std::vector<std::uint8_t>& Readback::get() const & {
  const auto completion = ticket_.wait();
  if (!completion.ok()) {
    throw Error(completion.status, "download did not complete successfully");
  }
  return *data_;
}

std::vector<std::uint8_t> Readback::get() && {
  // A copied Readback can have other readers of the same immutable snapshot.
  const auto& bytes = static_cast<const Readback&>(*this).get();
  if (data_.unique()) {
    return std::move(*data_);
  }
  return bytes;
}

} // namespace aigpu::b2
