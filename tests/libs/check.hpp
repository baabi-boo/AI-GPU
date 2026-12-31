// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <exception>

namespace check {

inline uint64_t count = 0;

inline void require(bool condition, const char* expression, const char* file, unsigned line) {
  if (!condition) {
    std::fprintf(stderr, "%s:%u: check failed: %s\n", file, line, expression);
    std::exit(1);
  }
  ++count;
}

inline void close(double actual, double expected, double absolute, double relative,
                  const char* file, unsigned line) {
  double tolerance = absolute + relative * std::abs(expected);
  if (!std::isfinite(actual) || !std::isfinite(expected) || std::abs(actual - expected) > tolerance) {
    std::fprintf(stderr, "%s:%u: got %.17g expected %.17g tolerance %.17g\n",
                 file, line, actual, expected, tolerance);
    std::exit(1);
  }
  ++count;
}

template <typename Exception, typename F>
bool throws(F&& run) {
  try {
    run();
  } catch (const Exception&) {
    return true;
  }
  return false;
}

inline int done(const char* suite) {
  std::printf("%s passed %llu checks\n", suite, static_cast<unsigned long long>(count));
  return 0;
}

} // namespace check

#define REQUIRE(...) check::require((__VA_ARGS__), #__VA_ARGS__, __FILE__, __LINE__)
#define NEAR(value, expected, atol, rtol) check::close(value, expected, atol, rtol, __FILE__, __LINE__)
