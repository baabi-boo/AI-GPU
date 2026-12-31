// SPDX-License-Identifier: Apache-2.0
#include "aigpu_quant/delayed/launch.hpp"
#include "aigpu_quant/delayed/plan.hpp"
#include "tensor_fixture.hpp"

#include <array>
#include <cmath>

namespace {

using namespace tensor_fixture;
namespace dq = q::delayed;

dq::Configuration config(uint32_t format, uint32_t mode = AIGPU_Q_CURRENT) {
  dq::Configuration shape{};
  shape.rows = 9;
  shape.cols = 37;
  shape.history = 3;
  shape.interval = 1;
  shape.format = format;
  shape.mode = mode;
  return shape;
}

dq::Recipe recipe(uint32_t format) {
  dq::Recipe result;
  REQUIRE(dq::Recipe::build(config(format), result) == Status::ok);
  return result;
}

void midpoints(uint32_t format) {
  auto shape = recipe(format);
  auto spec = shape.spec();
  auto code = q::encoding(spec.format);
  dq::Codec codec;
  REQUIRE(dq::Codec::open(spec, codec) == Status::ok);
  q::Statistics stats;
  auto test = [&](float x, uint32_t expected) {
    dq::Lane lane;
    REQUIRE(codec.encode(x, 1, lane, stats) == Status::ok);
    REQUIRE(lane.code == expected);
    float restored;
    REQUIRE(q::decode(expected, spec.format, restored) == Status::ok);
    REQUIRE(q::bits_of(lane.restored) == q::bits_of(restored));
  };
  for (uint32_t raw = 0; raw < code.sign()*2; ++raw) {
    float value;
    if (q::decode(raw, spec.format, value) != Status::ok) {
      continue;
    }
    test(value, raw);
    if (raw >= code.largest) {
      continue;
    }
    float next;
    REQUIRE(q::decode(raw + 1, spec.format, next) == Status::ok);
    float halfway = static_cast<float>((double(value) + next) / 2);
    uint32_t tie = raw + (raw & 1);
    test(halfway, tie);
    test(std::nextafter(halfway, value), raw);
    test(std::nextafter(halfway, next), raw + 1);
    if (code.integer()) {
      test(-halfway, (code.sign() * 2 - tie) % (code.sign()*2));
    } else {
      test(-halfway, code.sign() | tie);
    }
  }
  test(dq::largest, code.largest);
  test(-dq::largest, code.integer() ? code.sign() : code.sign() | code.largest);
}

void precision() {
  for (auto format : {AIGPU_Q_E4M3FN, AIGPU_Q_E5M2, AIGPU_Q_MXE3M2, AIGPU_Q_MXE2M3,
                      AIGPU_Q_MXFP4, AIGPU_Q_INT8, AIGPU_Q_INT4, AIGPU_Q_FP16, AIGPU_Q_BF16}) {
    midpoints(format);
  }
  // The exact ratio is just above a midpoint. Dividing in FP32
  // first produces an exact tie that rounds in the other direction.
  float scale = (8388608.f + 15) * 0x1p-23f;
  float value = 8912912.f * 0x1p-23f;
  REQUIRE(value / scale == 1.0625f && double(value) / scale > 1.0625);
  dq::Codec codec;
  dq::Lane lane;
  q::Statistics stats;
  REQUIRE(codec.encode(1, 1, lane, stats) == Status::wrong_order);
  REQUIRE(dq::Codec::open({q::Format::e4m3fn}, codec) == Status::ok);
  REQUIRE(codec.encode(value, scale, lane, stats) == Status::ok);
  REQUIRE(lane.code == 57 && lane.restored == 1.125f * scale);
  REQUIRE(codec.encode(-value, scale, lane, stats) == Status::ok && lane.code == 185);
  REQUIRE(codec.encode(NAN, scale, lane, stats) == Status::nonfinite);
  REQUIRE(codec.encode(1, 0, lane, stats) == Status::invalid_argument);
  REQUIRE(dq::Codec::open({q::Format::f32}, codec) == Status::unsupported);
  REQUIRE(dq::Codec::open({q::Format::tf32}, codec) == Status::unsupported);
}

void endpoints(uint32_t format) {
  auto shape = recipe(format);
  auto limits = shape.bounds();
  REQUIRE(limits.minimum > 0 && limits.maximum > limits.minimum);
  REQUIRE(shape.permits(limits.minimum) && shape.permits(limits.maximum));
  REQUIRE(!shape.permits(std::nextafter(limits.maximum, INFINITY)));
  float points[] = {0.f, dq::smallest, 0x1p-126f, 0x1p-64f, .5f, 1.f, 7.25f,
                    0x1p65f, 0x1p120f, dq::largest};
  for (float source : points) {
    float scale;
    REQUIRE(shape.select(source, 0, scale) == Status::ok);
    for (float multiplier : {limits.minimum, scale, limits.maximum}) {
      dq::Codec codec;
      REQUIRE(dq::Codec::open(shape.spec(multiplier), codec) == Status::ok);
      for (float peak : points) {
        dq::BlockScale block;
        REQUIRE(codec.block(peak, block) == Status::ok);
        REQUIRE(block.value > 0 && std::isfinite(block.value));
        q::Statistics stats;
        for (float sample : {peak, -peak, dq::smallest, -dq::largest, dq::largest}) {
          dq::Lane lane;
          REQUIRE(codec.encode(sample, block.value, lane, stats) == Status::ok);
          REQUIRE(std::isfinite(lane.restored));
          REQUIRE(lane.restored == 0 || std::signbit(lane.restored) == std::signbit(sample));
        }
        REQUIRE(stats.input_peak == dq::largest && std::isfinite(stats.max_error));
      }
    }
  }
  auto settings = config(format);
  settings.flags = AIGPU_Q_POWER_OF_TWO;
  settings.margin = 31;
  REQUIRE(dq::Recipe::build(settings, shape) == Status::ok);
  for (float source : points) {
    float scale;
    REQUIRE(shape.select(source, 0, scale) == Status::ok);
    REQUIRE(dq::binary(scale));
    double requested = source * double(1u << 31) / dq::range(shape.spec(), false);
    REQUIRE(scale >= requested || scale == shape.bounds().maximum);
  }
  settings.minimum = .26f;
  settings.maximum = .49f;
  REQUIRE(dq::Recipe::build(settings, shape) == Status::invalid_argument);
}

void histories() {
  auto settings = config(AIGPU_Q_E4M3FN, AIGPU_Q_DELAYED_MAX);
  settings.peers = 2;
  settings.interval = 2;
  dq::Recipe scheme;
  REQUIRE(dq::Recipe::build(settings, scheme) == Status::ok);
  float ring[3]{};
  float remote[]{224, 0};
  auto peers = view(remote).read_only();
  auto history = view(ring);
  dq::State state{};
  dq::Decision decision;
  for (float local : {112.f, 448.f, 224.f, 56.f, 56.f, 56.f}) {
    REQUIRE(dq::History::evaluate(scheme, state, history.read_only(), peers, local, decision) == Status::ok);
    REQUIRE(decision.observed == std::max(local, 224.f));
    auto bad = decision;
    bad.next = 0;
    REQUIRE(dq::History::commit(scheme, state, history, peers, bad) == Status::wrong_order);
    REQUIRE(state.steps == decision.step);
    REQUIRE(dq::History::commit(scheme, state, history, peers, decision) == Status::ok);
    REQUIRE(dq::History::commit(scheme, state, history, peers, decision) == Status::wrong_order);
    REQUIRE(state.scale == (state.steps == 1 || state.steps == 6 ? .5f : 1.f));
    REQUIRE(ring[(state.steps-1)%3] == decision.observed);
  }
  remote[0] = NAN;
  REQUIRE(dq::History::verify(scheme, state, history.read_only(), peers, decision) == Status::nonfinite);
  remote[0] = -1;
  REQUIRE(dq::History::verify(scheme, state, history.read_only(), peers, decision) == Status::invalid_argument);
  remote[0] = 0;
  ring[2] = -1;
  REQUIRE(dq::History::verify(scheme, state, history.read_only(), peers, decision) == Status::malformed);
  ring[2] = dq::largest;
  settings.mode = AIGPU_Q_DELAYED_RMS;
  REQUIRE(dq::Recipe::build(settings, scheme) == Status::ok);
  REQUIRE(dq::History::evaluate(scheme, state, history.read_only(), peers, 0, decision) == Status::ok);
  NEAR(decision.reference, dq::largest / std::sqrt(3.), 0, 2e-7);
  REQUIRE(decision.next == state.scale);
  state.steps = UINT64_MAX;
  REQUIRE(dq::check_state(scheme, state) == Status::overflow);
  state = {};
  REQUIRE(dq::History::evaluate(scheme, state, history.read_only(), peers, 0, decision) == Status::malformed);
  REQUIRE(dq::History::evaluate(scheme, state, {}, peers, 0, decision) == Status::insufficient_storage);
  REQUIRE(dq::History::evaluate(scheme, state, history.read_only(), {}, 0, decision)
          == Status::insufficient_storage);
}

void layout(uint32_t format, Layout order) {
  auto shape = recipe(format);
  constexpr size_t rows = 9;
  constexpr size_t cols = 37;
  Pitched src({rows, cols, Layout::column_major, {q::Format::bf16}});
  auto values = src.fill(signal(rows * cols, 17));
  std::vector<dq::Maximum> peaks(dq::tiles(shape.config()));
  dq::Observe observe{src.tensor(), location(peaks), 3};
  t::Metrics metrics;
  REQUIRE(t::run_host(observe, 7, metrics) == Status::ok);
  REQUIRE(metrics.elements == values.size());
  float peak;
  REQUIRE(dq::reduce({peaks.data(), peaks.size()}, values.size(), 3, peak) == Status::ok);
  float expected = 0;
  for (float value : values) {
    expected = std::max(expected, std::abs(value));
  }
  REQUIRE(peak == expected);
  std::swap(peaks[0], peaks[1]);
  REQUIRE(dq::reduce({peaks.data(), peaks.size()}, values.size(), 3, peak) == Status::wrong_order);
  float scale;
  REQUIRE(shape.select(peak, 0, scale) == Status::ok);
  Pitched target(shape.shape(order, scale));
  std::vector<float> reconstructed(values.size() + 1, -7);
  dq::Cast op{src.tensor(), target.output(), location(reconstructed)};
  REQUIRE(t::run_host(op, 5, metrics) == Status::ok);
  REQUIRE(metrics.elements == values.size() && metrics.conversion.input_peak == expected);
  auto packed = target.packed();
  auto decoded = packed.values();
  float error = 0;
  for (size_t i = 0; i < decoded.size(); ++i) {
    REQUIRE(q::bits_of(reconstructed[i]) == q::bits_of(decoded[i]));
    error = std::max(error, std::abs(values[i] - decoded[i]));
  }
  REQUIRE(error == metrics.conversion.max_error && reconstructed.back() == -7);
  op.restored = {};
  REQUIRE(t::run_host(op, 1, metrics) == Status::ok);
  REQUIRE(target.packed().data == packed.data && target.packed().scales == packed.scales);
  op.restored = {target.output().data.address, sizeof(float) * values.size()};
  REQUIRE(op.check() == Status::overlap);
  op.restored = {location(reconstructed).address, 1};
  REQUIRE(op.check() == Status::insufficient_storage);
}

void plans() {
  auto shape = config(AIGPU_Q_MXFP4);
  shape.flags = AIGPU_Q_COLUMNS | AIGPU_Q_RESTORE | AIGPU_Q_RESTORE_COLUMNS;
  shape.peers = 7;
  dq::Plan plan;
  dq::Workspace work;
  REQUIRE(plan.bind({}, work) == Status::wrong_order);
  REQUIRE(dq::Plan::build(shape, plan) == Status::ok);
  auto sizes = plan.sizes();
  REQUIRE(sizes.elements == 333 && sizes.bits == 4 && sizes.block == 32);
  REQUIRE(sizes.row_bytes == 9*32 && sizes.row_scales == 9*2);
  REQUIRE(sizes.column_bytes == 37*16 && sizes.column_scales == 37);
  REQUIRE(sizes.workspace_bytes == 2*24 + 32 + (7+3)*4);
  REQUIRE(sizes.device_bytes == sizes.workspace_bytes + 333*12 + 9*34 + 37*17);
  REQUIRE(plan.bind({64, sizes.device_bytes - 1}, work) == Status::insufficient_storage);
  REQUIRE(plan.bind({65, sizes.device_bytes}, work) == Status::misaligned);
  REQUIRE(plan.bind({64, sizes.device_bytes}, work) == Status::ok);
  REQUIRE(plan.check(work) == Status::ok);
  auto last = work.get(dq::Segment::column_scales);
  REQUIRE(last.address + last.bytes == 64 + sizes.device_bytes);
  dq::Cast cast;
  REQUIRE(plan.operation(work, 0, Layout::row_major, cast) == Status::invalid_argument);
  REQUIRE(plan.operation(work, 1, Layout::column_major, cast) == Status::ok);
  REQUIRE(cast.output.layout == Layout::column_major);
  REQUIRE(work.set(dq::Segment::input, work.get(dq::Segment::restored)) == Status::ok);
  REQUIRE(plan.check(work) == Status::overlap);
  REQUIRE(work.set(dq::Segment::count, {}) == Status::invalid_argument);
  dq::native::Engine empty;
  auto outcome = dq::native::run(empty, sizes.device_bytes - 1, shape, {});
  REQUIRE(outcome.status == Status::insufficient_storage);
  shape.rows = shape.cols = UINT32_MAX;
  REQUIRE(dq::Plan::build(shape, plan) == Status::overflow);
  REQUIRE(plan.sizes().elements == 333);
}

} // namespace

int main() {
  precision();
  plans();
  histories();
  for (unsigned format = 0; format <= AIGPU_Q_BF16; ++format) {
    endpoints(format);
    layout(format, Layout::row_major);
    layout(format, Layout::column_major);
  }
  return check::done("delayed scaling, representable boundaries and dual-orientation payloads");
}
