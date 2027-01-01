// SPDX-License-Identifier: Apache-2.0
#include <aigpu/ccl/owner.h>

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <random>
#include <vector>

namespace {

using Shape = aigpuCclOwnerShape;
using Input = aigpuCclOwnerInput;
using Receipt = aigpuCclOwnerReceipt;
using Pair = aigpuCclOwnerPair;

unsigned checks;
uint64_t launches;
uint64_t products;

void check(bool valid, int line, const char* expression) {
  if (!valid) {
    std::fprintf(stderr, "comparison:%d: %s failed (%s)\n", line, expression, aigpuCclOwnerLastError());
    std::exit(EXIT_FAILURE);
  }
  ++checks;
}

#define VERIFY(expr) check((expr), __LINE__, #expr)
#define OK(expr) VERIFY((expr) == AIGPU_CCL_OK)

class Session {
public:
  explicit Session(const char* image = nullptr) {
    aigpuCclOwnerOptions options;
    OK(aigpuCclOwnerDefaults(image ? AIGPU_CCL_OWNER_SIMX : AIGPU_CCL_OWNER_HOST, &options));
    if (image) {
      options.image = image;
      options.block_threads = 4;
    }
    OK(aigpuCclOwnerOpen(&options, &handle_));
  }

  Session(const Session&) = delete;
  Session& operator=(const Session&) = delete;

  ~Session() {
    OK(aigpuCclOwnerClose(handle_));
  }

  std::vector<Pair> compute(const Shape& shape, const Input& input, const float* table,
                            Receipt& receipt) const {
    aigpuCclOwnerPlan plan;
    OK(aigpuCclOwnerEstimate(handle_, &shape, &plan));
    std::vector<Pair> output(plan.pairs);
    aigpuCclOwnerToken token;
    OK(aigpuCclOwnerBegin(handle_, &shape, &input, &token));
    for (uint32_t i = 0; i < shape.owned; i += shape.tile) {
      uint32_t size = std::min(shape.tile, shape.owned - i);
      OK(aigpuCclOwnerPush(handle_, token, i + shape.first, size, table + i * shape.width,
                            size * shape.width));
    }
    OK(aigpuCclOwnerFinish(handle_, token, output.data(), output.size(), &receipt));
    VERIFY(receipt.upload_bytes == plan.upload_bytes);
    VERIFY(receipt.download_bytes == plan.download_bytes);
    VERIFY(receipt.considered + receipt.filtered == shape.owned * shape.queries);
    VERIFY(receipt.products == receipt.considered * shape.width);
    VERIFY(receipt.sentinels + receipt.selected == output.size());
    return output;
  }

private:
  aigpuCclOwner handle_ = 0;
};

float sample(std::mt19937& rng) {
  uint32_t exponent = rng() % 255;
  uint32_t bits = (rng() & 0x807fffffu) | (exponent << 23);
  float value;
  std::memcpy(&value, &bits, sizeof(bits));
  return value;
}

void compare(const Session& cpu, const Session& device, Shape shape, std::mt19937& rng, bool filter) {
  std::vector<float> vectors(shape.width * shape.queries);
  std::vector<float> table(shape.owned * shape.width);
  for (auto& value : vectors) {
    value = sample(rng);
  }
  for (auto& value : table) {
    value = sample(rng);
  }
  std::fill_n(vectors.begin(), shape.width, 0.0f);
  std::fill_n(table.begin(), shape.width, -0.0f);
  std::copy_n(table.begin() + shape.width, shape.width, table.begin() + 2 * shape.width);

  std::vector<uint64_t> offsets{0};
  std::vector<uint32_t> rows;
  for (uint32_t q = 0; q < shape.queries; ++q) {
    if (filter) {
      for (uint32_t row = 0; row < shape.rows; ++row) {
        if (row != shape.padding && (q == 2 || rng() % 7 == 0)) {
          rows.push_back(row);
        }
      }
    }
    offsets.push_back(rows.size());
  }
  shape.exclusions = static_cast<uint32_t>(rows.size());
  Input input{vectors.data(), offsets.data(), rows.data(), vectors.size(), offsets.size(), rows.size()};
  Receipt host;
  Receipt native;
  auto actual = device.compute(shape, input, table.data(), native);
  shape.tile = 1;
  auto expected = cpu.compute(shape, input, table.data(), host);
  VERIFY(host.backend == AIGPU_CCL_OWNER_HOST);
  VERIFY(native.backend == AIGPU_CCL_OWNER_SIMX);
  VERIFY(native.launches == native.pushes && native.launches > 0);
  VERIFY(native.issued_threads == ((shape.queries + 3) / 4) * 4 * native.launches);
  VERIFY(native.considered == host.considered);
  VERIFY(native.replacements == host.replacements);
  VERIFY(native.norm_products == host.norm_products);
  VERIFY(actual.size() == expected.size());
  for (size_t i = 0; i < actual.size(); ++i) {
    if (std::memcmp(&actual[i], &expected[i], sizeof(Pair))) {
      std::fprintf(stderr, "pair %zu: actual %lld %a expected %lld %a\n", i,
                   static_cast<long long>(actual[i].row), actual[i].score,
                   static_cast<long long>(expected[i].row), expected[i].score);
    }
    VERIFY(actual[i].row == expected[i].row);
    VERIFY(!std::memcmp(&actual[i].score, &expected[i].score, sizeof(double)));
  }
  launches += native.launches;
  products += native.products;
}

} // namespace

int main(int argc, char** argv) {
  VERIFY(argc == 1 || argc == 2);
  std::mt19937 rng(0xd0234b);
  {
    Session cpu;
    Session device(argc == 1 ? "kernel.vxbin" : argv[1]);
    for (const auto metric : {AIGPU_CCL_OWNER_DOT, AIGPU_CCL_OWNER_COSINE}) {
      Shape group{sizeof(Shape), static_cast<uint32_t>(metric), 19, 3, 13, 17, 7, 5, 9, 5, 0, 0};
      compare(cpu, device, group, rng, true);
      Shape small{sizeof(Shape), static_cast<uint32_t>(metric), 8, 0, 8, 23, 4, 8,
                  AIGPU_CCL_OWNER_NO_PADDING, 8, 0, 0};
      compare(cpu, device, small, rng, false);
    }
  }
  std::printf("owner FP32 comparison: %u checks, %llu SimX launches, %llu dot coordinates\n",
              checks, static_cast<unsigned long long>(launches), static_cast<unsigned long long>(products));
}
