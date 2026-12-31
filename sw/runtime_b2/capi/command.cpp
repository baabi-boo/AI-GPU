// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::capi {

std::vector<Use> uses(std::size_t count, const aigpuUse* arguments) {
  check_array(arguments, count, 1024);
  std::vector<Use> result;
  result.reserve(count);
  for (std::size_t i = 0; i < count; ++i) {
    result.push_back({*get<Buffer>(arguments[i].buffer), mode(arguments[i].mode)});
  }
  return result;
}

Callback::Callback(aigpuHostFunction function, void* data, aigpuDestroyFunction destroy) noexcept
    : function_(function)
    , data_(data)
    , destroy_(destroy) {}

Callback::~Callback() {
  if (destroy_) {
    try {
      destroy_(data_);
    } catch (...) {
      // A C++ client violated the callback contract. A destructor can run
      // on a worker between commands and has no caller to report this to.
    }
  }
}

void append_arguments(std::vector<aigpuArgument>& descriptors, Arguments& args) {
  for (std::size_t i = 0; i < args.count(); ++i) {
    const Mode access = args.mode(i);
    descriptors.push_back({access == Mode::write ? nullptr : args.read(i),
                           access == Mode::read ? nullptr : args.write(i),
                           args.size(i), static_cast<aigpuAccess>(access)});
  }
}

void Callback::run(Arguments& first, Arguments* second) const {
  std::vector<aigpuArgument> descriptors;
  descriptors.reserve(first.count() + (second ? second->count() : 0));
  append_arguments(descriptors, first);
  if (second) {
    append_arguments(descriptors, *second);
  }
  auto result = function_(data_, descriptors.empty() ? nullptr : descriptors.data(),
                          descriptors.size());
  if (result != AIGPU_SUCCESS) {
    const auto code = static_cast<Code>(result);
    throw Error(code, std::string("C host function returned ") + name(code));
  }
}

} // namespace aigpu::b2::capi

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuCallbackCreate(aigpuHostFunction function, void* data,
                                aigpuDestroyFunction destroy, aigpuCallback* callback) {
  return invoke([&] {
    require(function, Code::invalid_argument, "missing host function");
    Output<Callback> result(callback);
    result.emplace(function, data, destroy);
  });
}

aigpuResult aigpuCommandMarker(const char* text, aigpuCommand* result) {
  return command(result, [&] {
    return Command::marker(label(text));
  });
}

aigpuResult aigpuCommandHost(const char* text, size_t count, const aigpuUse* arguments,
                             aigpuCallback callback, aigpuCommand* result) {
  return command(result, [&] {
    auto function = get<Callback>(callback);
    return Command::host(label(text), uses(count, arguments), [function](Arguments& args) {
      function->run(args);
    });
  });
}

aigpuResult aigpuCommandCopy(aigpuBuffer destination, aigpuBuffer source, aigpuCommand* result) {
  return command(result, [&] {
    return Command::copy(*get<Buffer>(destination), *get<Buffer>(source));
  });
}

aigpuResult aigpuCommandUpload(aigpuBuffer destination, const void* source, size_t bytes,
                               aigpuCommand* result) {
  return command(result, [&] {
    return Command::upload(*get<Buffer>(destination), source, bytes);
  });
}

aigpuResult aigpuCommandFill(aigpuBuffer destination, const void* pattern, size_t bytes,
                             aigpuCommand* result) {
  return command(result, [&] {
    return Command::fill(*get<Buffer>(destination), pattern, bytes);
  });
}

aigpuResult aigpuCommandLabel(aigpuCommand command, char* destination, size_t capacity,
                              size_t* bytes) {
  return invoke([&] {
    copy_text(get<Command>(command)->label(), destination, capacity, bytes);
  });
}

aigpuResult aigpuCommandKind(aigpuCommand command, char* destination, size_t capacity,
                             size_t* bytes) {
  return invoke([&] {
    copy_text(name(get<Command>(command)->kind()), destination, capacity, bytes);
  });
}
