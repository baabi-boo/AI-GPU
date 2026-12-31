// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/weights/fit.hpp"
#include "aigpu_blas/weights/launch.hpp"
#include "aigpu_blas/weights/projection.hpp"
#include "aigpu_flash/resources.hpp"
#include "check.hpp"

#include <algorithm>
#include <limits>
#include <numeric>
#include <random>

namespace {

using namespace aigpu::blas::weights;
using aigpu::flash::native::Resource;
using aigpu::flash::native::Resources;
using aigpu::kernels::view;
using Plan = aigpu::dnn::batch::Layout<Model>;

void layouts() {
  Sizes sizes;
  Shape s{5, 37, 13, 3, AIGPU_WEIGHT_SIGNED, 2, AIGPU_WEIGHT_ORDER, 0};
  REQUIRE(requirements(s, sizes) == Status::ok);
  REQUIRE(sizes.groups == 3 && sizes.code_bytes == 5);
  REQUIRE(sizes.record_offset == 64 + 37 * 8 && sizes.override_offset == 16);
  REQUIRE(sizes.record_bytes == 32 && sizes.image_bytes == 64 + 37 * 8 + 15 * 32);
  s.cols = 0;
  REQUIRE(requirements(s, sizes) == Status::invalid_shape);
  s.cols = 12;
  REQUIRE(requirements(s, sizes) == Status::invalid_shape);
  s.cols = 13;
  s.encoding = AIGPU_WEIGHT_NF4;
  REQUIRE(requirements(s, sizes) == Status::unsupported);
  s.bits = 4;
  s.outliers = 14;
  REQUIRE(requirements(s, sizes) == Status::invalid_shape);
  s.group = s.cols = 33;
  s.outliers = 33;
  REQUIRE(requirements(s, sizes) == Status::invalid_shape);
  s.outliers = 0;
  s.flags = 2;
  REQUIRE(requirements(s, sizes) == Status::unsupported);
  s.flags = 0;
  s.rows = s.cols = UINT32_MAX;
  s.group = 1;
  REQUIRE(requirements(s, sizes) == Status::overflow);
  REQUIRE(sizes.record_bytes == 32);
}

void plans() {
  Model m;
  auto& c = m.config;
  c.weight = {3, 7, 3, 4, AIGPU_WEIGHT_SIGNED, 0, 0, 0};
  c.tokens = 5;
  c.alpha = 2;
  c.input_type = AIGPU_WEIGHT_F16;
  c.weight_type = AIGPU_WEIGHT_TF32;
  for (size_t optional = 0; optional <= 14; optional += 2) {
    c.optional = optional;
    c.beta = optional & 8 ? 2 : 0;
    for (uint32_t gradients = 0; gradients < 16; ++gradients) {
      c.gradients = gradients;
      for (uint32_t controls = 0; controls < 4; ++controls) {
        c.controls = controls;
        for (uint32_t p = 1; p <= 3; ++p) {
          c.partitions = p;
          Footprint footprint{};
          auto outcome = native::describe(c, footprint);
          if (gradients & ~(optional | 1U)) {
            REQUIRE(outcome.status == Status::invalid_argument);
            continue;
          }
          REQUIRE(outcome.success());
          size_t work = 8 * ((controls & 2 ? 35 : 0) + (p > 1 ? 30 * p : 0)
                             + (gradients & 3 ? 15 : 0));
          REQUIRE(footprint.workspace_bytes == work);
          size_t result = 15;
          size_t input = gradients ? 15 : 0;
          for (size_t i = 0; i < 4; ++i) {
            size_t dim = i == 0 ? 35 : i == 1 ? 3 : 15;
            size_t count = (optional | 1) & (1U << i) ? dim : 0;
            REQUIRE(footprint.elements[i] == count);
            input += count;
            result += gradients & (1U << i) ? count : 0;
          }
          REQUIRE(footprint.result_elements == 15);
          REQUIRE(footprint.staging_bytes == 4 * result);
          REQUIRE(footprint.device_bytes == 4 * (result + input) + work + (controls & 1 ? 5 : 0));
          REQUIRE(footprint.resident_bytes == 64 + 9 * 12);
        }
      }
    }
  }
  c.partitions = 4;
  REQUIRE(m.check() == Status::invalid_shape);
  c.partitions = 1;
  c.input_type = AIGPU_WEIGHT_F32;
  REQUIRE(m.check() == Status::invalid_argument);
  c.controls = 0;
  c.alpha = 0;
  REQUIRE(m.check() == Status::invalid_argument);
  c.alpha = std::numeric_limits<float>::infinity();
  REQUIRE(m.check() == Status::nonfinite);
  c.alpha = 1;
  c.activation = 7;
  REQUIRE(m.check() == Status::unsupported);
  c.activation = 0;
  c.weight_type = 4;
  REQUIRE(m.check() == Status::unsupported);
  c.weight_type = 1;
  c.tokens = c.weight.rows = UINT32_MAX;
  Plan plan;
  REQUIRE(Plan::describe(m, plan) == Status::overflow);
}

void round_trip() {
  std::mt19937 gen(85057);
  for (uint32_t bits = 2; bits <= 8; ++bits) {
    for (uint32_t mode = 0; mode <= (bits == 4 ? 3U : 1U); ++mode) {
      for (uint32_t width : {1, 3, 7, 8, 11, 17, 32, 67}) {
        for (uint32_t n : {0U, 1U, std::min(width, 32U)}) {
          Shape shape{4, 67, width, bits, mode, n, AIGPU_WEIGHT_ORDER, 0};
          std::vector<float> weights(4 * 67);
          std::vector<float> importance(67);
          std::vector<uint32_t> order(67);
          std::iota(order.begin(), order.end(), 0);
          std::shuffle(order.begin(), order.end(), gen);
          for (auto& x : weights) {
            x = (int(gen() % 8191) - 4095) / 128.f;
          }
          for (auto& x : importance) {
            x = float(gen() % 29);
          }
          Pack args{weights.data(), importance.data(), order.data(), 0, 0};
          Sizes sizes;
          REQUIRE(requirements(shape, sizes) == Status::ok);
          std::vector<uint8_t> bytes(sizes.image_bytes + 2, 47);
          Span<uint8_t> image{bytes.data() + 1, sizes.image_bytes};
          Statistics initial;
          REQUIRE(pack(shape, args, image, &initial) == Status::ok);
          args.trials = 9;
          args.minimum = .42f;
          Statistics stats;
          REQUIRE(pack(shape, args, image, &stats) == Status::ok);
          REQUIRE(stats.weighted_error <= initial.weighted_error * (1 + 1e-12));
          REQUIRE(stats.overrides == 4 * (n * (sizes.groups - 1)
                                         + std::min<size_t>(n, group_size(shape, sizes.groups - 1))));
          REQUIRE(bytes.front() == 47 && bytes.back() == 47);
          std::vector<float> output(weights.size());
          REQUIRE(unpack(image.read_only(), {output.data(), output.size()}) == Status::ok);
          long double squared = 0;
          long double weighted = 0;
          double largest = 0;
          size_t zeros = 0;
          for (size_t j = 0; j < weights.size(); ++j) {
            REQUIRE(std::isfinite(output[j]));
            double diff = double(output[j]) - weights[j];
            squared += diff * diff;
            weighted += diff * diff * importance[j % 67];
            largest = std::max(largest, std::abs(diff));
            zeros += output[j] == 0;
          }
          NEAR(stats.weighted_error, weighted, 0, 1e-13);
          NEAR(stats.squared_error, squared, 0, 1e-13);
          REQUIRE(stats.max_error == largest && stats.zeros == zeros);
          if (n == width) {
            REQUIRE(output == weights && stats.squared_error == 0);
          }
        }
      }
    }
  }
}

void corrupt() {
  Shape s{1, 6, 4, 3, AIGPU_WEIGHT_SIGNED, 2, AIGPU_WEIGHT_ORDER, 0};
  float w[] = {-8, 0, 3, 2, 6, 4};
  uint32_t order[] = {0, 1, 2, 3, 4, 5};
  Pack args{w, nullptr, order, 0, 0};
  Sizes sizes;
  REQUIRE(requirements(s, sizes) == Status::ok);
  std::vector<uint8_t> clean(sizes.image_bytes);
  REQUIRE(pack(s, args, {clean.data(), clean.size()}, nullptr) == Status::ok);
  auto bad = [&](size_t index, uint8_t value) {
    auto bytes = clean;
    REQUIRE(bytes[index] != value);
    bytes[index] = value;
    float output[] = {99, 98, 97, 96, 95, 94};
    REQUIRE(unpack({bytes.data(), bytes.size()}, view(output)) != Status::ok);
    for (size_t i = 0; i < 6; ++i) {
      REQUIRE(output[i] == 99 - i);
    }
  };
  bad(0, 0);
  bad(8, 32);
  bad(28, 19);
  bad(40, 0);
  bad(48, 17);
  bad(63, 8);
  bad(64, 2);
  bad(68, 31);
  bad(64 + 4 * 6 + 4, 4);
  size_t p = sizes.record_offset;
  bad(p + 3, 255);
  bad(p + 4, 0);
  bad(p + 8, 0);
  bad(p + 9, 255);
  bad(p + 10, 11);
  bad(p + sizes.override_offset, 8);
  bad(p + sizes.override_offset + 8, 0);
  bad(p + sizes.record_bytes + 8, 255);
  auto original = clean;
  order[5] = 4;
  REQUIRE(pack(s, args, {clean.data(), clean.size()}, nullptr) == Status::malformed);
  REQUIRE(clean == original);
  order[5] = 8;
  REQUIRE(pack(s, args, {clean.data(), clean.size()}, nullptr) == Status::invalid_argument);
  REQUIRE(clean == original);
}

void bounds() {
  float maximum = std::numeric_limits<float>::max();
  float tiny = std::numeric_limits<float>::denorm_min();
  float values[] = {-maximum, maximum, 0, -1, 1, 0, -tiny, tiny, 0};
  Pack args{values, nullptr, nullptr, 15, tiny};
  float decoded[9];
  for (uint32_t mode = 0; mode < 4; ++mode) {
    Shape s{3, 3, 3, 4, mode, 0, 0, 0};
    uint8_t packed[64 + 3 * 12];
    REQUIRE(pack(s, args, view(packed), nullptr) == Status::ok);
    REQUIRE(unpack(view(packed).read_only(), view(decoded)) == Status::ok);
    REQUIRE(decoded[0] < -maximum / 2 && decoded[1] > maximum / 2);
    REQUIRE(decoded[6] == -tiny && decoded[7] == tiny);
    REQUIRE(decoded[2] == 0 && decoded[5] == 0 && decoded[8] == 0);
  }
  Shape affine{1, 2, 2, 3, AIGPU_WEIGHT_AFFINE, 0, 0, 0};
  float endpoints[] = {-9, 9};
  uint8_t record[64 + 12];
  REQUIRE(pack(affine, {endpoints, nullptr, nullptr, 0, 0}, view(record), nullptr) == Status::ok);
  REQUIRE(record[64 + 4] == 4);
  REQUIRE(detail::nearest(.5, 3) == 0);
  REQUIRE(detail::nearest(1.5, 3) == 2);
  REQUIRE(detail::nearest(2.5, 3) == 2);
  REQUIRE(detail::nearest_table({1, 1, 1, 4, AIGPU_WEIGHT_E2M1, 0, 0, 0}, -3.5) == 14);
}

void resources() {
  struct A final : Resource {
    uint64_t retained() const noexcept override {
      return 17;
    }
  };
  struct B final : Resource {
    uint64_t retained() const noexcept override {
      return 29;
    }
  };
  Resources r;
  REQUIRE(r.available(50) == 50);
  auto& first = r.get<A>();
  REQUIRE(r.available(50) == 33);
  r.get<B>();
  REQUIRE(&first == &r.get<A>());
  REQUIRE(r.available(50) == 4 && !r.available(45) && !r.available(0));
  r.clear();
  REQUIRE(r.available(50) == 50);
}

} // namespace

int main() {
  layouts();
  plans();
  round_trip();
  corrupt();
  bounds();
  resources();
  return check::done("Frozen weights, arbitrary widths, packed image validation and projections");
}
