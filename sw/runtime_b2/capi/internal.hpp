// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu.h>
#include <aigpu/runtime.hpp>

#include <algorithm>
#include <cstring>
#include <limits>
#include <mutex>
#include <optional>
#include <type_traits>

namespace aigpu::b2::capi {

inline void require(bool condition, Code code, const char* explanation) {
  if (!condition) {
    throw Error(code, explanation);
  }
}

inline aigpuResult status(Code code) noexcept {
  return static_cast<aigpuResult>(code);
}

aigpuResult finish(Code code, const char* message) noexcept;

template <typename Function>
aigpuResult invoke(Function function) noexcept {
  try {
    if constexpr (std::is_void_v<std::invoke_result_t<Function>>) {
      function();
      return finish(Code::success, "");
    } else {
      const Code code = function();
      return finish(code, code == Code::success ? "" : name(code));
    }
  } catch (const Error& error) {
    return finish(error.code(), error.what());
  } catch (const std::bad_alloc& error) {
    return finish(Code::out_of_memory, error.what());
  } catch (const std::length_error& error) {
    return finish(Code::out_of_range, error.what());
  } catch (const std::exception& error) {
    return finish(Code::internal_error, error.what());
  } catch (...) {
    return finish(Code::internal_error, "unknown exception at C API boundary");
  }
}

template <typename T>
T& output(T* pointer) {
  require(pointer != nullptr, Code::invalid_argument, "missing output pointer");
  return *pointer;
}

template <typename T>
void check_options(const T& options) {
  require(options.struct_size >= sizeof(T), Code::invalid_argument, "short options structure");
}

template <typename T>
void check_array(const T* items, std::size_t count, std::size_t limit) {
  require(count <= limit && count <= PTRDIFF_MAX / sizeof(T),
          Code::out_of_range, "array length exceeds limit");
  require(items != nullptr || count == 0, Code::invalid_argument, "missing array");
}

template <typename T>
const T& at(const std::vector<T>& values, std::size_t index) {
  require(index < values.size(), Code::out_of_range, "index outside snapshot");
  return values[index];
}

template <typename E>
E choice(std::uint32_t value, E maximum, const char* reason) {
  require(value <= static_cast<std::uint32_t>(maximum), Code::invalid_argument, reason);
  return static_cast<E>(value);
}

template <typename T>
const T& input(const T* pointer) {
  require(pointer != nullptr, Code::invalid_argument, "missing input pointer");
  return *pointer;
}

inline bool flag(std::uint32_t value) {
  require(value <= 1, Code::invalid_argument, "flag must be zero or one");
  return value == 1;
}

inline Mode mode(aigpuAccess access) {
  return choice(access, Mode::read_write, "invalid buffer access mode");
}

inline std::chrono::nanoseconds timeout(std::uint64_t nanoseconds) {
  using Duration = std::chrono::nanoseconds;
  if (nanoseconds == AIGPU_WAIT_FOREVER) {
    return Duration::max();
  }
  require(nanoseconds <= static_cast<std::uint64_t>(Duration::max().count()),
          Code::out_of_range, "duration exceeds signed nanoseconds");
  return Duration(nanoseconds);
}

std::string label(const char* text);
void copy_bytes(const void* source, std::size_t count, void* destination,
                std::size_t capacity, std::size_t* bytes);
void copy_text(const std::string& text, char* destination, std::size_t capacity, std::size_t* bytes);

template <std::size_t Size>
void fixed_text(char (&storage)[Size], std::string_view text) {
  require(text.size() < Size, Code::internal_error, "string exceeds output field");
  std::memcpy(storage, text.data(), text.size());
  storage[text.size()] = '\0';
}

struct Callback {
  Callback(aigpuHostFunction function, void* data, aigpuDestroyFunction destroy) noexcept;
  Callback(const Callback&) = delete;
  Callback& operator=(const Callback&) = delete;
  ~Callback();
  void run(Arguments& first, Arguments* second = nullptr) const;

private:
  aigpuHostFunction function_;
  void* data_;
  aigpuDestroyFunction destroy_;
};

struct Payload {
  explicit Payload(aigpuObjectType type)
      : type(type) {}

  virtual ~Payload() = default;
  const aigpuObjectType type;
};

// A slot with no payload cannot be acquired, even by guessing its next
// generation. Reservation and publication are separate so an out-of-memory
// error cannot strand an admitted command without its ticket.
aigpuHandle reserve_slot();
void abandon_slot(aigpuHandle handle) noexcept;
void publish(aigpuHandle handle, std::shared_ptr<Payload> payload) noexcept;
std::shared_ptr<Payload> lookup(aigpuHandle handle);

template <typename T>
inline constexpr aigpuObjectType object_type = 0;

using SharedContext = std::shared_ptr<Context>;

Options options_from(const aigpuContextOptions* source);
aigpuContextOptions context_options(const Options& value);
aigpuPoolStats pool_stats(const PoolStats& value);

template <> inline constexpr auto object_type<SharedContext> = aigpuObjectType(AIGPU_TYPE_CONTEXT);
template <> inline constexpr auto object_type<Stream> = aigpuObjectType(AIGPU_TYPE_STREAM);
template <> inline constexpr auto object_type<Buffer> = aigpuObjectType(AIGPU_TYPE_BUFFER);
template <> inline constexpr auto object_type<Ticket> = aigpuObjectType(AIGPU_TYPE_TICKET);
template <> inline constexpr auto object_type<Event> = aigpuObjectType(AIGPU_TYPE_EVENT);
template <> inline constexpr auto object_type<Readback> = aigpuObjectType(AIGPU_TYPE_READBACK);
template <> inline constexpr auto object_type<Command> = aigpuObjectType(AIGPU_TYPE_COMMAND);
template <> inline constexpr auto object_type<Callback> = aigpuObjectType(AIGPU_TYPE_CALLBACK);

template <typename T>
struct Box final : Payload {
  Box()
      : Payload(object_type<T>) {
    static_assert(object_type<T> != 0, "C handle must have a public type identifier");
  }

  std::optional<T> object;
};

template <typename T>
std::shared_ptr<T> get(aigpuHandle handle) {
  auto box = std::dynamic_pointer_cast<Box<T>>(lookup(handle));
  require(box != nullptr, Code::invalid_handle, "object has the wrong type");
  return std::shared_ptr<T>(box, &*box->object);
}

// Independent C handles can retain one partition's host context.
template <>
inline SharedContext get<Context>(aigpuHandle handle) {
  return *get<SharedContext>(handle);
}

template <typename T>
std::vector<T> objects(std::size_t count, const aigpuHandle* handles, std::size_t limit) {
  check_array(handles, count, limit);
  std::vector<T> result;
  result.reserve(count);
  for (std::size_t i = 0; i < count; ++i) {
    result.emplace_back(*get<T>(handles[i]));
  }
  return result;
}

template <typename T>
class Output final {
public:
  explicit Output(aigpuHandle* result)
      : result_(output(result))
      , box_(std::make_shared<Box<T>>())
      , handle_(reserve_slot()) {}

  Output(const Output&) = delete;
  Output& operator=(const Output&) = delete;

  ~Output() {
    if (handle_ != 0) {
      abandon_slot(handle_);
    }
  }

  template <typename... Args>
  void emplace(Args&&... args) {
    box_->object.emplace(std::forward<Args>(args)...);
    publish(handle_, std::move(box_));
    result_ = handle_;
    handle_ = 0;
  }

  void commit(T value) noexcept {
    static_assert(std::is_nothrow_move_constructible_v<T>);
    emplace(std::move(value));
  }

private:
  aigpuHandle& result_;
  std::shared_ptr<Box<T>> box_;
  aigpuHandle handle_;
};

template <typename T, typename Function>
aigpuResult create(aigpuHandle* destination, Function function) noexcept {
  return invoke([&] {
    Output<T> result(destination);
    result.commit(function());
  });
}

template <typename Function>
aigpuResult command(aigpuCommand* destination, Function function) noexcept {
  return create<Command>(destination, function);
}

template <typename T, typename Function>
aigpuResult snapshot(aigpuHandle* handle, std::size_t* count, Function function) {
  return invoke([&] {
    auto& length = output(count);
    require(static_cast<void*>(count) != static_cast<void*>(handle),
            Code::invalid_argument, "list handle and count must not alias");
    Output<T> result(handle);
    auto records = function();
    length = records.size();
    result.commit(std::move(records));
  });
}

void append_arguments(std::vector<aigpuArgument>& descriptors, Arguments& arguments);
std::vector<Use> uses(std::size_t count, const aigpuUse* arguments);
std::vector<Ticket> tickets(std::size_t count, const aigpuTicket* waits);
aigpuCompletion completion(Completion value);
Code report(Completion value, aigpuCompletion* result);
aigpuProfile profile(const Profile& value);

} // namespace aigpu::b2::capi
