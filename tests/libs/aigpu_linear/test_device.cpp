// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/training.hpp"
#include "aigpu_dnn/affine_gradient.hpp"
#include "aigpu_dnn/map.hpp"
#include "tensor_vx.hpp"

using namespace tensor_fixture;
namespace l = aigpu::blas::linear;
namespace d = aigpu::dnn;
using q::Format;
using q::Scaling;

namespace {

constexpr Layout rows = Layout::row_major;
constexpr Layout cols = Layout::column_major;

void convert(const fixture::Device& device) {
  DeviceTensor x(device, {3, 35, cols, {Format::bf16}});
  DeviceTensor y(device, {3, 35, rows, {Format::e2m3, Scaling::mx}});
  auto values = x.fill(signal(105));
  fixture::Buffer<float> gains(device, 3);
  gains.write({-2, 0, 0.5});
  t::Convert op{x.tensor(), y.output(), {gains.location(), {}}, {}};
  auto result = launch(device, "aigpu_convert", op, 2);
  for (size_t i = 0; i < values.size(); ++i) {
    values[i] *= i < 35 ? -2.0f : i < 70 ? 0.0f : 0.5f;
  }
  Encoded encoded(y.host.shape);
  auto stats = encoded.fill(values);
  REQUIRE(result.conversion.zeros == stats.zeros);
  REQUIRE(result.conversion.clipped == stats.clipped);
  y.expect(encoded.values());
  y.host.scales.at(y.host.scale_pitch) = 0xff;
  y.upload();
  launch(device, "aigpu_convert", t::Convert{y.tensor(), x.output(), {}, {}},
         1, VX_CFG_NUM_THREADS, Status::nonfinite);
}

void derivatives(const fixture::Device& device) {
  q::Shape shape{3, 4, rows, {Format::f32}};
  DeviceTensor x(device, {3, 4, cols, {Format::e4m3fn}});
  DeviceTensor gate(device, shape);
  DeviceTensor residual(device, shape);
  DeviceTensor output(device, shape);
  DeviceTensor dy(device, shape);
  DeviceTensor dx(device, shape);
  DeviceTensor dg(device, shape);
  DeviceTensor dr(device, shape);
  DeviceTensor dz(device, shape);
  auto input_values = x.fill(signal(12, 31));
  auto gate_values = gate.fill(signal(12, 47));
  auto residual_values = residual.fill(signal(12, 58));
  auto upstream = dy.fill(signal(12, 61));
  fixture::Buffer<float> gains(device, 4);
  fixture::Buffer<float> bias(device, 4);
  std::vector<float> gain_values{0.25f, 0.5f, 1.25f, -1};
  std::vector<float> bias_values{0.5f, -0.75f, 0.5f, 0.125f};
  gains.write(gain_values);
  bias.write(bias_values);
  d::Epilogue ep;
  ep.gate = gate.tensor();
  ep.residual = residual.tensor();
  ep.alpha = 0.25f;
  ep.beta = -0.125f;
  ep.columns = {gains.location(), bias.location()};
  ep.function.kind = d::Activation::silu;
  launch(device, "aigpu_pointwise", d::Pointwise{x.tensor(), output.output(), ep});
  d::PointwiseBackward back{x.tensor(), dy.tensor(), ep, dx.output(), dg.output(), dr.output(),
                            dz.output()};
  launch(device, "aigpu_pointwise_backward", back);
  std::vector<float> y(12), deriv(12), gate_grad(12), res_grad(12), pre(12);
  std::vector<float> db(4), coefficient(4);
  for (size_t i = 0; i < 12; ++i) {
    double z = input_values[i] * ep.alpha * gain_values[i % 4] + bias_values[i % 4]
             + residual_values[i] * ep.beta;
    double logistic = 1 / (1 + std::exp(-z));
    double activation = z * logistic;
    y[i] = gate_values[i] * activation;
    pre[i] = upstream[i] * gate_values[i] * logistic * (1 + z * (1 - logistic));
    deriv[i] = pre[i] * ep.alpha * gain_values[i % 4];
    gate_grad[i] = upstream[i] * activation;
    res_grad[i] = pre[i] * ep.beta;
    db[i % 4] += pre[i];
    coefficient[i % 4] += pre[i] * ep.alpha * input_values[i];
  }
  output.expect(y, 1e-6, 2e-6);
  dx.expect(deriv, 1e-6, 3e-6);
  dg.expect(gate_grad, 1e-6, 3e-6);
  dr.expect(res_grad, 1e-6, 3e-6);
  dz.expect(pre, 1e-6, 3e-6);
  DeviceTensor d_bias(device, {1, 4, cols, {Format::f32}});
  DeviceTensor d_gain(device, d_bias.host.shape);
  d::AffineGradient grad;
  REQUIRE(d::AffineGradient::bind(ep, d::Axis::columns, dz.tensor(), x.tensor(),
                                  d_bias.output(), d_gain.output(), grad) == Status::ok);
  launch(device, "aigpu_affine_gradient", grad);
  d_bias.expect(db, 3e-6, 4e-6);
  d_gain.expect(coefficient, 3e-6, 4e-6);
}

void structured(const fixture::Device& device) {
  constexpr size_t k = 9;
  DeviceTensor x(device, {2, k, rows, {Format::f32}});
  DeviceTensor packed(device, {2, 6, rows, {Format::e3m2, Scaling::mx}});
  DeviceTensor unpacked(device, {2, k, cols, {Format::bf16}});
  std::vector<float> input{1, -2, 3, 4, 0, 3, -7, 5, 1, 4, 4, 4, 4, 0, 0, 0, 0, -1};
  std::vector<float> expected{0, 0, 3, 4, 0, 0, -7, 5, 1, 4, 4, 0, 0, 0, 0, 0, 0, -1};
  x.fill(input);
  fixture::Buffer<uint8_t> selectors(device, 8);
  selectors.fill(0x5a);
  fixture::Buffer<l::Discarded> loss(device, 2);
  l::Operand sparse{packed.output(), selectors.location(), 4, k};
  l::Compress compress{x.tensor(), sparse, loss.location(), l::Selection::largest};
  launch(device, "aigpu_compress", compress);
  auto discarded = loss.read();
  l::Discarded total;
  REQUIRE(compress.summarize({discarded.data(), discarded.size()}, total) == Status::ok);
  REQUIRE(total.removed == 5 && total.squared == 46 && total.maximum == 4);
  auto masks = selectors.read();
  REQUIRE(masks == std::vector<uint8_t>({0xcc, 3, 0x5a, 0x5a, 0x33, 3, 0x5a, 0x5a}));
  launch(device, "aigpu_expand", l::Expand{sparse, unpacked.output()});
  unpacked.expect(expected);
  DeviceTensor b(device, {k, 3, cols, {Format::e2m3, Scaling::mx}});
  auto right = b.fill(signal(k * 3));
  DeviceTensor out(device, {2, 3, cols, {Format::e2m1, Scaling::nvfp4}});
  DeviceTensor saved(device, {2, 3, cols, {Format::f32}});
  DeviceTensor down(device, {2, 1, rows, {Format::f16}});
  DeviceTensor up(device, {1, 3, cols, {Format::f16}});
  down.fill({1, -2});
  up.fill({1, -1, 3});
  l::Product product;
  product.left = sparse;
  product.right = l::Operand::dense(b.tensor());
  product.output = out.output();
  product.saved = saved.output();
  product.mode = l::Arithmetic::compensated;
  product.epilogue.function.kind = d::Activation::relu;
  product.adapter = {l::Operand::dense(down.tensor()), l::Operand::dense(up.tensor()), -0.25f};
  launch(device, "aigpu_linear", product);
  std::vector<float> values{-0.25f, 0.25f, -0.75f, 0.5f, -0.5f, 1.5f};
  for (size_t i = 0; i < values.size(); ++i) {
    for (size_t j = 0; j < k; ++j) {
      values[i] += expected[i / 3 * k + j] * right[j * 3 + i % 3];
    }
  }
  saved.expect(values);
  for (auto& value : values) {
    value = std::max(0.0f, value);
  }
  Encoded encoded(out.host.shape);
  encoded.fill(values);
  out.expect(encoded.values());
  masks[1] |= 0x80;
  selectors.write(masks);
  launch(device, "aigpu_linear", product, 1, VX_CFG_NUM_THREADS, Status::malformed);
}

void warp_vector(const fixture::Device& device, bool transpose) {
  constexpr size_t k = 39;
  constexpr size_t m = 3;
  DeviceTensor a(device, {m, k, rows, {Format::e2m1, Scaling::mx}});
  DeviceTensor b(device, {k, 1, cols, {Format::f16}});
  DeviceTensor y(device, {m, 1, rows, {Format::f32}});
  auto x = a.fill(signal(m * k, 9));
  auto v = b.fill(signal(k, 11));
  l::WarpVector request;
  request.lanes = VX_CFG_NUM_THREADS;
  auto& product = request.product;
  product.left = l::Operand::dense(transpose ? b.tensor().transpose() : a.tensor());
  product.right = l::Operand::dense(transpose ? a.tensor().transpose() : b.tensor());
  product.output = transpose ? y.output().transpose() : y.output();
  std::vector<float> expected(m);
  for (size_t row = 0; row < m; ++row) {
    for (size_t col = 0; col < k; ++col) {
      expected[row] += x[row * k + col] * v[col];
    }
  }
  launch(device, "aigpu_warp_vector", request, 2);
  y.expect(expected);
  // Corrupt the last quartet of only the second output line.
  a.host.scales.at(a.host.scale_pitch + 1) = 0xff;
  a.upload();
  launch(device, "aigpu_warp_vector", request, 2, VX_CFG_NUM_THREADS, Status::nonfinite);
}

void resident_layer(const fixture::Device& device) {
  using namespace aigpu::blas::device;
  Context context{device.device, device.queue, device.module};
  Arena arena;
  Engine engine;
  REQUIRE(!arena.size() && !arena.device() && !engine.collecting());
  REQUIRE(Engine::create(context, 0, true, engine).status == Status::invalid_shape);
  REQUIRE(Engine::create(context, 2, true, engine).success());
  REQUIRE(engine.max_blocks() == 2 && engine.context().module == device.module);
  q::Shape matrix{2, 2, rows, {Format::f32}};
  q::Shape rank{2, 1, rows, {Format::f32}};
  q::Shape up{1, 2, cols, {Format::f32}};
  q::Shape mx{2, 2, rows, {Format::e2m3, Scaling::mx}};
  q::Shape shapes[] = {matrix, matrix, rank, up, rank, matrix, matrix, matrix,
                       matrix, matrix, matrix, rank, rank, up, mx};
  size_t bytes;
  REQUIRE(Arena::required({}, bytes) == Status::invalid_shape);
  REQUIRE(Arena::required(view(shapes).read_only(), bytes) == Status::ok);
  REQUIRE(Arena::allocate(context, view(shapes).read_only(), arena).success());
  REQUIRE(arena.bytes() == bytes && arena.size() == std::size(shapes));
  auto slot = [&](size_t i) {
    t::Tensor result;
    REQUIRE(arena.view(i, result, t::Access::writable) == Status::ok);
    REQUIRE(result.check() == Status::ok);
    return result;
  };
  auto upload = [&](size_t i, std::vector<float> source) {
    q::Shape shape;
    REQUIRE(arena.shape(i, shape) == Status::ok);
    q::Statistics stats;
    REQUIRE(arena.encode(context, i, input(source, shape.rows, shape.cols), &stats).success());
    REQUIRE(stats.max_error == 0);
  };
  upload(0, {1, 2, 3, -1});
  upload(1, {1, 0, 0, 2});
  upload(2, {1, -1});
  upload(3, {2, 1});
  upload(7, {1, 0, 0, 1});
  l::Layer layer;
  auto& product = layer.main;
  product.left = l::Operand::dense(slot(0));
  product.right = l::Operand::dense(slot(1));
  product.saved = slot(5);
  product.output = slot(6);
  product.adapter = {l::Operand::dense(slot(4)), l::Operand::dense(slot(3)), 0.5f};
  layer.factor = l::Operand::dense(slot(2));
  l::DeviceRunner runner(engine);
  REQUIRE(layer.forward(runner) == Status::ok);
  REQUIRE(runner.completed() == 2 && runner.metrics().elements == 10);
  REQUIRE(engine.resolved() == 1);
  l::Gradients grad;
  grad.upstream = slot(7);
  grad.d_product = slot(8);
  grad.d_input = slot(9);
  grad.d_weight = slot(10);
  grad.d_projected = slot(11);
  grad.d_factor = slot(12);
  grad.d_up = slot(13);
  REQUIRE(layer.backward(grad, runner) == Status::ok);
  REQUIRE(runner.completed() == 8 && runner.last_step() == l::Step::d_input);
  REQUIRE(runner.outcome().success() && engine.resolved() == 2);
  std::vector<float> forward(4), dx(4), dw(4), da(2), db(2);
  auto read = [](size_t i, std::vector<float>& target, size_t rows, size_t cols) {
    return Arena::Readback{i, contiguous<float>({target.data(), target.size()}, rows, cols)};
  };
  Arena::Readback batch[] = {read(6, forward, 2, 2), read(9, dx, 2, 2), read(10, dw, 2, 2),
                             read(12, da, 2, 1), read(13, db, 1, 2)};
  REQUIRE(arena.publish(context, view(batch).read_only()).success());
  REQUIRE(forward == std::vector<float>({0, 3.5f, 7, 0}));
  REQUIRE(dx == std::vector<float>({2, -1, 0.5f, 1.5f}));
  REQUIRE(dw == std::vector<float>({1, 3, 2, -1}));
  REQUIRE(da == std::vector<float>({2.5f, 1.5f}));
  REQUIRE(db == std::vector<float>({-0.5f, 2}));
  l::DeviceGradients tape;
  t::Tensor accessed;
  REQUIRE(tape.get(l::Derivative::input, accessed) == Status::incomplete);
  l::Training training;
  training.weights = false;
  training.storage = {Format::f16};
  REQUIRE(tape.prepare(context, layer, training).success());
  REQUIRE(tape.plan().size() == 5);
  REQUIRE(tape.run(engine, layer, slot(7)).success());
  REQUIRE(tape.ready() && tape.last_step() == l::Step::d_input && tape.metrics().elements == 14);
  REQUIRE(tape.get(l::Derivative::input, accessed) == Status::ok);
  REQUIRE(accessed.format == Format::f16 && accessed.access == t::Access::input);
  REQUIRE(tape.get(l::Derivative::weight, accessed) == Status::invalid_argument);
  std::vector<float> checked_dx(4), checked_db(2);
  l::DeviceGradients::Readback readbacks[] = {
      {l::Derivative::input, read(0, checked_dx, 2, 2).destination},
      {l::Derivative::up, read(0, checked_db, 1, 2).destination}};
  REQUIRE(tape.publish(context, view(readbacks).read_only()).success());
  REQUIRE(checked_dx == dx && checked_db == db);
  REQUIRE(tape.run(engine, layer, slot(2)).status == Status::invalid_shape);
  REQUIRE(!tape.ready() && tape.publish(context, view(readbacks).read_only()).status == Status::incomplete);
  t::Metrics converted;
  REQUIRE(aigpu::blas::device::convert(engine, arena, 6, arena, 14, &converted).success());
  REQUIRE(converted.elements == 4 && engine.resolved() == 3);
  Encoded encoded(mx);
  REQUIRE(arena.download(context, 14, encoded.writable()).success());
  Encoded expected(mx);
  expected.fill(forward);
  REQUIRE(expected.data == encoded.data && expected.scales == encoded.scales);
  expected.scales[0] = 0xff;
  REQUIRE(arena.upload(context, 14, expected.view()).status == Status::nonfinite);
  REQUIRE(arena.upload(context, 14, encoded.view()).success());
  std::vector<float> decoded(4);
  REQUIRE(arena.decode(context, 14, read(14, decoded, 2, 2).destination).success());
  REQUIRE(decoded == encoded.values());
  batch[1] = batch[0];
  REQUIRE(arena.publish(context, view(batch).read_only()).status == Status::overlap);
  // Write a valid signed-byte result through an alternative view of the
  // first scale code. Reading it as E8M0 now fails after the first slot read.
  t::Tensor scale;
  REQUIRE(t::Tensor::bind({2, 1, rows, {Format::i8}}, slot(14).scales, {},
                          t::Access::writable, scale) == Status::ok);
  REQUIRE(engine.run(t::Convert{slot(4), scale, {}, {}}).success());
  std::fill(forward.begin(), forward.end(), -23.0f);
  batch[1] = read(14, decoded, 2, 2);
  REQUIRE(arena.publish(context, view(batch).read_only()).status == Status::nonfinite);
  REQUIRE(forward == std::vector<float>(4, -23.0f));
  REQUIRE(Engine::create(context, 1, false, engine).success());
  t::Convert operation{slot(6), slot(14), {}, {}};
  REQUIRE(engine.run(operation, &converted).status == Status::invalid_argument);
  REQUIRE(engine.run(operation).success());
  REQUIRE(engine.resolved() == 1 && !engine.collecting());
  operation.output = operation.input;
  REQUIRE(engine.run(operation).status == Status::overlap);
}

} // namespace

int main() {
  fixture::Device device;
  convert(device);
  derivatives(device);
  structured(device);
  warp_vector(device, false);
  warp_vector(device, true);
  resident_layer(device);
  return check::done("RV64 linear algebra and derivatives");
}
