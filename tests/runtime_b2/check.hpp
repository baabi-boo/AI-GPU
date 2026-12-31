// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "aigpu/runtime.hpp"
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <mutex>

namespace checks {

[[noreturn]] inline void failed(const char* location, int line, const char* expression) {
  std::fprintf(stderr, "%s:%d: check failed: %s\n", location, line, expression);
  std::abort();
}

template <typename Function>
void throws(aigpu::b2::Code code, Function function, const char* file, int line) {
  try {
    function();
  } catch (const aigpu::b2::Error& error) {
    if (error.code() != code) {
      std::fprintf(stderr, "expected %s, saw %s (%s)\n", aigpu::b2::name(code),
                   aigpu::b2::name(error.code()), error.what());
      failed(file, line, "wrong error");
    }
    return;
  }
  failed(file, line, "did not throw");
}

class Gate {
public:
  void hold() {
    std::unique_lock<std::mutex> lock(mutex_);
    ++arrivals_;
    cv_.notify_all();
    if (!cv_.wait_for(lock, std::chrono::seconds(15), [this] { return open_; })) {
      failed(__FILE__, __LINE__, "gate release timed out");
    }
  }

  void wait(unsigned count = 1) {
    std::unique_lock<std::mutex> lock(mutex_);
    if (!cv_.wait_for(lock, std::chrono::seconds(10), [this, count] { return arrivals_ >= count; })) {
      failed(__FILE__, __LINE__, "gate arrival timed out");
    }
  }

  void open() {
    std::lock_guard<std::mutex> lock(mutex_);
    open_ = true;
    cv_.notify_all();
  }

private:
  unsigned arrivals_ = 0;
  bool open_ = false;
  std::mutex mutex_;
  std::condition_variable cv_;
};

} // namespace checks

#define CHECK(expr) do { if (!(expr)) { checks::failed(__FILE__, __LINE__, #expr); } } while (false)
#define THROWS(code, expr) checks::throws(code, [&] { static_cast<void>(expr); }, __FILE__, __LINE__)
