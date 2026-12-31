// SPDX-License-Identifier: Apache-2.0
#include "context.hpp"
#include "write.hpp"

#include <ATen/CPUGeneratorImpl.h>
#include <ATen/ops/bernoulli.h>
#include <ATen/ops/exponential.h>
#include <ATen/ops/normal.h>
#include <ATen/ops/random.h>
#include <ATen/ops/uniform.h>
#include <torch/library.h>

#include <array>
#include <mutex>

namespace aigpu::framework {
namespace {

// Each logical device has its own MT19937 stream. Keeping a separate
// CPU generator object also prevents reference operations from advancing
// the user's global CPU stream or a generator on another ordinal.
class Generator final : public c10::GeneratorImpl {
public:
  explicit Generator(DeviceIndex ordinal)
      : c10::GeneratorImpl(Device(kType, ordinal), c10::DispatchKeySet(kKey)),
        host_(at::detail::createCPUGenerator()) {}

  static c10::DeviceType device_type() {
    return kType;
  }

  uint64_t current_seed() const override {
    return host_.current_seed();
  }

  void set_current_seed(uint64_t value) override {
    host_.set_current_seed(value);
  }

  uint64_t seed() override {
    return host_.seed();
  }

  void set_offset(uint64_t) override {
    TORCH_CHECK(false, "aigpu host RNG has no counter offset");
  }

  uint64_t get_offset() const override {
    TORCH_CHECK(false, "aigpu host RNG has no counter offset");
  }

  void set_state(const c10::TensorImpl& state) override {
    host_.unsafeGetGeneratorImpl()->set_state(state);
  }

  c10::intrusive_ptr<c10::TensorImpl> get_state() const override {
    return host_.unsafeGetGeneratorImpl()->get_state();
  }

  at::Generator host() const {
    return host_;
  }

private:
  Generator* clone_impl() const override {
    auto next = std::make_unique<Generator>(device_.index());
    next->host_ = host_.clone();
    return next.release();
  }

  at::Generator host_;
};

struct Sources {
  std::array<std::once_flag, kMaxDevices> ready{};
  std::array<at::Generator, kMaxDevices> defaults{};
};

using Optional = std::optional<at::Generator>;

template <class Fill>
Tensor& produce(Tensor& target, const Optional& source, const char* name, Fill fill) {
  const auto ordinal = index(target.device().index());
  auto generator = source.has_value() ? *source : default_generator(ordinal);
  auto* impl = at::check_generator<Generator>(generator);
  TORCH_CHECK(generator.device() == target.device(), "generator ordinal differs from output");
  check_distinct_elements(target);
  Tensor output = host_view(target);
  {
    std::lock_guard<std::mutex> lock(generator.mutex());
    fill(output, impl->host());
  }
  record(name, ordinal);
  return target;
}

Tensor& uniform(Tensor& target, double low, double high, Optional source) {
  return produce(target, source, "rng.uniform", [&](Tensor& out, at::Generator rng) {
    out.uniform_(low, high, rng);
  });
}

Tensor& normal(Tensor& target, double mean, double deviation, Optional source) {
  return produce(target, source, "rng.normal", [&](Tensor& out, at::Generator rng) {
    out.normal_(mean, deviation, rng);
  });
}

Tensor& exponential(Tensor& target, double rate, Optional source) {
  return produce(target, source, "rng.exponential", [&](Tensor& out, at::Generator rng) {
    out.exponential_(rate, rng);
  });
}

Tensor& random_all(Tensor& target, Optional source) {
  return produce(target, source, "rng.random", [&](Tensor& out, at::Generator rng) {
    out.random_(rng);
  });
}

Tensor& random_upper(Tensor& target, int64_t high, Optional source) {
  return produce(target, source, "rng.random", [&](Tensor& out, at::Generator rng) {
    out.random_(high, rng);
  });
}

Tensor& random_interval(Tensor& target, int64_t low, std::optional<int64_t> high, Optional source) {
  return produce(target, source, "rng.random", [&](Tensor& out, at::Generator rng) {
    out.random_(low, high, rng);
  });
}

Tensor& coin(Tensor& target, double probability, Optional source) {
  return produce(target, source, "rng.bernoulli", [&](Tensor& out, at::Generator rng) {
    out.bernoulli_(probability, rng);
  });
}

Tensor& coins(Tensor& target, const Tensor& probabilities, Optional source) {
  TORCH_CHECK(probabilities.device() == target.device(), "probabilities must be on the same device");
  auto p = host_view(probabilities);
  return produce(target, source, "rng.bernoulli", [&](Tensor& out, at::Generator rng) {
    out.bernoulli_(p, rng);
  });
}

Tensor random_state(int64_t ordinal) {
  auto generator = default_generator(index(ordinal));
  std::lock_guard<std::mutex> guard(generator.mutex());
  return generator.get_state();
}

void restore(int64_t ordinal, const Tensor& state) {
  TORCH_CHECK(state.device().is_cpu() && state.scalar_type() == at::kByte
                  && state.dim() == 1 && state.is_contiguous(),
              "expected a contiguous byte RNG state on the CPU");
  auto generator = default_generator(index(ordinal));
  std::lock_guard<std::mutex> guard(generator.mutex());
  generator.set_state(state);
}

void manual_seed(int64_t ordinal, int64_t seed) {
  auto generator = default_generator(index(ordinal));
  std::lock_guard<std::mutex> guard(generator.mutex());
  generator.set_current_seed(static_cast<uint64_t>(seed));
}

int64_t initial_seed(int64_t ordinal) {
  auto generator = default_generator(index(ordinal));
  std::lock_guard<std::mutex> guard(generator.mutex());
  return static_cast<int64_t>(generator.current_seed());
}

} // namespace

at::Generator new_generator(DeviceIndex ordinal) {
  return at::make_generator<Generator>(index(ordinal));
}

const at::Generator& default_generator(DeviceIndex ordinal) {
  static Sources sources;
  auto id = index(ordinal);
  std::call_once(sources.ready[id], [id]() {
    at::Generator fresh = new_generator(id);
    fresh.seed();
    sources.defaults[id] = fresh;
  });
  return sources.defaults[id];
}

TORCH_LIBRARY_FRAGMENT(aigpu_runtime, module) {
  module.def("rng_state(int ordinal) -> Tensor", random_state);
  module.def("restore(int ordinal, Tensor state) -> ()", restore);
  module.def("manual_seed(int ordinal, int seed) -> ()", manual_seed);
  module.def("initial_seed(int ordinal) -> int", initial_seed);
}

TORCH_LIBRARY_IMPL(aten, PrivateUse1, module) {
  module.impl("uniform_", uniform);
  module.impl("normal_", normal);
  module.impl("exponential_", exponential);
  module.impl("random_", random_all);
  module.impl("random_.to", random_upper);
  module.impl("random_.from", random_interval);
  module.impl("bernoulli_.float", coin);
  module.impl("bernoulli_.Tensor", coins);
}

} // namespace aigpu::framework
