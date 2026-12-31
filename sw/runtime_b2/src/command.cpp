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

Transfer::Transfer(const Use& use)
    : use(use)
    , bytes(use.buffer.size()) {
  if (use.mode != Mode::write) {
    std::memcpy(bytes.data(), data(use.buffer), bytes.size());
  }
}

void Transfer::commit() noexcept {
  if (use.mode != Mode::read) {
    std::memcpy(data(use.buffer), bytes.data(), bytes.size());
  }
}

Definition::Definition(Kind kind, std::string label, std::vector<Use> uses, HostFunction function)
    : kind(kind)
    , label(std::move(label))
    , uses(std::move(uses))
    , function(std::move(function)) {
  require(!this->label.empty() && this->label.size() <= 256
          && this->label.find('\0') == std::string::npos,
          Code::invalid_argument, "command labels require 1 to 256 non-NUL bytes");
  require(this->uses.size() <= 1024, Code::out_of_range, "too many command arguments");
  require(kind == Kind::retire || static_cast<bool>(this->function), Code::invalid_argument, "missing host function");
  for (std::size_t i = 0; i < this->uses.size(); ++i) {
    const Use& use = this->uses[i];
    require(Access::owner(use.buffer) != nullptr, Code::invalid_handle, "empty command argument");
    require(use.buffer.active(), Code::retired, "retired command argument");
    require(use.mode == Mode::read || use.mode == Mode::write || use.mode == Mode::read_write,
            Code::invalid_argument, "invalid access mode");
    for (std::size_t j = 0; j < i; ++j) {
      require(!conflicts(this->uses[j], use),
              Code::invalid_argument, "writable command arguments overlap");
    }
    if (kind != Kind::retire) {
      const auto bytes = use.buffer.size();
      staging_bytes = checked_add(staging_bytes, bytes);
      if (use.mode != Mode::write) {
        read_bytes = checked_add(read_bytes, bytes);
      }
      if (use.mode != Mode::read) {
        write_bytes = checked_add(write_bytes, bytes);
      }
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
  for (auto& transfer : transfers) {
    transfer.commit();
  }
}

Command Access::command(Kind kind, std::string label, std::vector<Use> uses,
                        HostFunction function) {
  return Command(std::make_shared<Definition>(kind, std::move(label),
                                             std::move(uses), std::move(function)));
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
  return checked(index).use.mode;
}

const std::uint8_t* Arguments::read(std::size_t index) const {
  auto& transfer = checked(index);
  detail::require(transfer.use.mode != Mode::write, Code::invalid_argument,
                  "cannot read a write-only argument");
  return transfer.bytes.data();
}

std::uint8_t* Arguments::write(std::size_t index) {
  auto& transfer = checked(index);
  detail::require(transfer.use.mode != Mode::read, Code::invalid_argument,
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
