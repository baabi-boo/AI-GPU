// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"

#include <aigpu/graph.hpp>
#include <aigpu/tensor.hpp>

#include <algorithm>
#include <cstring>
#include <limits>
#include <numeric>
#include <random>

using namespace aigpu::b2;

namespace {

using Bytes = std::vector<std::uint8_t>;

void validation() {
  Context context;
  auto data = context.allocate(512);
  auto matrix = TensorView::strided(data, 2, {3, 4}, {10, -2}, 8);
  CHECK(matrix.storage().offset() == 2 && matrix.storage().size() == 28 && matrix.origin() == 6);
  CHECK(matrix.rank() == 2 && matrix.elements() == 12 && matrix.packed_bytes() == 24);
  CHECK(matrix.element_bytes() == 2 && matrix.stride(1) == -2 && matrix.extent(0) == 3);
  CHECK(matrix.writable() && !matrix.dense() && !matrix.contiguous());
  CHECK(matrix.offset({1, 2}) == 12 && matrix.offset(6) == 12);
  auto vector = matrix.window({1, 1}, {1, 3});
  CHECK(vector.storage().offset() == 12 && vector.storage().size() == 6);
  CHECK(vector.reverse(1).contiguous() && vector.dense());
  auto reshaped = vector.reverse(1).reshape({3, 1});
  CHECK(reshaped.shape() == TensorShape({3, 1}));
  CHECK(reshaped.broadcast({2, 3, 5}).strides() == TensorStrides({0, 2, 0}));
  CHECK(!reshaped.broadcast({3, 2}).writable());
  auto view = TensorView::contiguous(data, 1, {2, 4, 8});
  auto sampled = view.slice(2, 7, 4, -2).permute({1, 2, 0});
  CHECK(sampled.shape() == TensorShape({4, 4, 2}));
  CHECK(sampled.strides() == TensorStrides({8, -2, 32}));
  CHECK(sampled.storage().offset() == 1 && sampled.storage().size() == 63);
  auto aligned = view.transpose(1, 2).reverse(2);
  auto overview = describe_copy(aligned, aligned);
  CHECK(overview.logical_bytes == 64 && overview.staging_bytes == 128);
  CHECK(overview.blocks == 1 && overview.bytes_per_block == 64);
  CHECK(!overview.preserves_padding && overview.overlapping_storage);
  CHECK(describe_copy(matrix, matrix).bytes_per_block == 8);
  auto tiny = TensorView::strided(data, 2, {3}, {1});
  CHECK(!tiny.writable());
  THROWS(Code::invalid_argument, copy_tensor(tiny, tiny));
  THROWS(Code::invalid_argument, fill_tensor(tiny, {1, 2}));
  THROWS(Code::invalid_argument, fill_tensor(matrix, {}));
  THROWS(Code::invalid_argument, copy_tensor(view, matrix));
  THROWS(Code::invalid_argument, copy_tensor(view, view.transpose(0, 1)));
  THROWS(Code::invalid_argument, pack_tensor(data, matrix));
  THROWS(Code::invalid_argument, unpack_tensor(matrix, data));
  THROWS(Code::invalid_argument, matrix.slice(0, 0, 1, 0));
  THROWS(Code::invalid_argument, matrix.slice(0, 0, 0, 1));
  THROWS(Code::out_of_range, matrix.slice(0, 0, 2, -1));
  THROWS(Code::out_of_range, matrix.slice(0, 0, SIZE_MAX, 1));
  THROWS(Code::out_of_range, matrix.window({0, 0}, {3, SIZE_MAX}));
  THROWS(Code::out_of_range, matrix.offset({3, 4}));
  THROWS(Code::out_of_range, matrix.offset(12));
  THROWS(Code::invalid_argument, matrix.offset(TensorShape{1}));
  THROWS(Code::invalid_argument, matrix.permute({0, 0}));
  THROWS(Code::invalid_argument, matrix.permute({0, 4}));
  THROWS(Code::invalid_argument, matrix.broadcast({4, 4}));
  THROWS(Code::invalid_argument, matrix.reshape({2, 6}));
  THROWS(Code::invalid_argument, view.reshape({8}));
  THROWS(Code::invalid_argument, view.windows(2, 3, 0));
  THROWS(Code::out_of_range, view.windows(2, 5, 1, 2));
  THROWS(Code::out_of_range, view.windows(2, SIZE_MAX, 1, 2));
  THROWS(Code::out_of_range, view.extent(3));
  THROWS(Code::out_of_range, view.stride(3));
  THROWS(Code::invalid_argument, TensorView::contiguous(data, 1, {}));
  THROWS(Code::invalid_argument, TensorView::contiguous(data, 1, {0, 4}));
  THROWS(Code::invalid_argument, TensorView::contiguous(data, 0, {1}));
  THROWS(Code::invalid_argument, TensorView::strided(data, 1, {2}, {}));
  THROWS(Code::invalid_handle, TensorView::contiguous({}, 4, {1}));
  THROWS(Code::invalid_handle, TensorView::strided({}, 1, {2}, {1}));
  THROWS(Code::out_of_range, TensorView::strided(data, 2, {3}, {-2}, 3));
  THROWS(Code::out_of_range, TensorView::strided(data, 2, {3}, {2}, 508));
  THROWS(Code::out_of_range, TensorView::strided(data, 1, {SIZE_MAX, 2}, {0, 0}));
  THROWS(Code::out_of_range, TensorView::strided(data, 1, {2}, {PTRDIFF_MIN}));
  THROWS(Code::out_of_range, TensorView::strided(data, 1, {4}, {PTRDIFF_MAX}));
  THROWS(Code::out_of_range, TensorView::contiguous(data, SIZE_MAX, {2}));
  THROWS(Code::out_of_range, TensorView::contiguous(data, 1, {513}));
  CHECK(context.stream().retire(data).wait().ok());
  THROWS(Code::retired, describe_copy(matrix, matrix));
  THROWS(Code::retired, view.transpose(0, 1));
}

struct Layout {
  TensorStrides strides;
  std::size_t origin = 0;
  std::size_t bytes = 0;

  Layout(const TensorShape& shape, std::size_t element_bytes, std::minstd_rand& rng, bool input)
      : strides(shape.size()) {
    std::vector<unsigned> axes(shape.size());
    std::iota(axes.begin(), axes.end(), 0);
    std::shuffle(axes.begin(), axes.end(), rng);
    origin = 3 + rng() % 9;
    bytes = element_bytes;
    std::size_t guard = origin + 11;
    for (auto i : axes) {
      bool broadcast = input && rng() % 5 == 0;
      std::ptrdiff_t step = broadcast ? 0 : bytes + rng() % 3;
      std::size_t distance = step * (shape[i] - 1);
      bytes += distance;
      if (rng() % 2) {
        origin += distance;
        step = -step;
      }
      strides[i] = step;
    }
    bytes += guard;
  }

  std::size_t position(std::size_t ordinal, const TensorShape& shape) const {
    std::ptrdiff_t index = static_cast<std::ptrdiff_t>(origin);
    for (std::size_t i = shape.size(); i-- > 0;) {
      index += static_cast<std::ptrdiff_t>(ordinal % shape[i]) * strides[i];
      ordinal /= shape[i];
    }
    CHECK(index >= 0);
    return static_cast<std::size_t>(index);
  }
};

void randomized_copies() {
  Context context;
  auto stream = context.stream();
  std::minstd_rand rng(8128);
  for (std::size_t sample = 0; sample < 480; ++sample) {
    const auto width = 1 + rng() % 7;
    TensorShape shape(1 + rng() % 8);
    std::size_t count = 1;
    for (auto& dim : shape) {
      dim = 1 + rng() % 3;
      count *= dim;
    }
    Layout in(shape, width, rng, true);
    Layout out(shape, width, rng, false);
    auto buffer = context.allocate(std::max(in.bytes, out.bytes));
    auto input = TensorView::strided(buffer, width, shape, in.strides, in.origin);
    auto output = TensorView::strided(buffer, width, shape, out.strides, out.origin);
    auto info = describe_copy(output, input);
    CHECK(info.blocks * info.bytes_per_block == width * count);
    CHECK(output.writable());
    Bytes initial(buffer.size());
    std::generate(initial.begin(), initial.end(), [&] { return rng(); });
    auto expected = initial;
    for (std::size_t i = 0; i < count; ++i) {
      const auto a = in.position(i, shape);
      const auto b = out.position(i, shape);
      CHECK(input.offset(i) + input.storage().offset() == a);
      CHECK(output.offset(i) + output.storage().offset() == b);
      std::copy_n(initial.begin() + a, width, expected.begin() + b);
    }
    stream.upload(buffer, initial.data(), initial.size());
    auto ticket = stream.submit(copy_tensor(output, input));
    CHECK(stream.download(buffer).get() == expected);
    CHECK(ticket.profile().kind == Kind::tensor_copy);
    CHECK(ticket.profile().bytes_written == output.storage().size());
    Bytes element(width);
    std::generate(element.begin(), element.end(), [&] { return rng(); });
    stream.submit(fill_tensor(output, element));
    for (std::size_t i = 0; i < count; ++i) {
      std::copy(element.begin(), element.end(), expected.begin() + out.position(i, shape));
    }
    CHECK(stream.download(buffer).get() == expected);
  }
}

void convolution_layout() {
  Context context;
  auto stream = context.stream();
  auto images = context.allocate(2 * 7 * 9 * 3);
  Bytes input(images.size());
  std::iota(input.begin(), input.end(), 0);
  stream.upload(images, input.data(), input.size());
  auto nhwc = TensorView::contiguous(images, 1, {2, 7, 9, 3});
  auto windows = nhwc.windows(1, 3, 2).windows(3, 3, 1, 2).permute({0, 1, 3, 2, 4, 5});
  CHECK(windows.shape() == TensorShape({2, 3, 5, 3, 3, 3}));
  CHECK(!windows.writable());
  auto columns = context.allocate(windows.packed_bytes());
  CHECK(stream.submit(pack_tensor(columns, windows)).wait().ok());
  auto result = stream.download(columns).get();
  Bytes expected;
  for (int batch = 0; batch < 2; ++batch) {
    for (int h = 0; h <= 4; h += 2) {
      for (int w = 0; w <= 4; ++w) {
        for (int r = 0; r < 3; ++r) {
          for (int c = 0; c < 3; ++c) {
            for (int channel = 0; channel < 3; ++channel) {
              expected.push_back(input[((batch * 7 + h + r) * 9 + w + 2 * c) * 3 + channel]);
            }
          }
        }
      }
    }
  }
  CHECK(result == expected);
  auto dst = context.allocate(2 * result.size());
  auto padded = TensorView::strided(dst, 1, {result.size()}, {2}, 1);
  stream.fill(dst, 17);
  stream.submit(unpack_tensor(padded, columns));
  auto bytes = stream.download(dst).get();
  for (std::size_t i = 0; i < expected.size(); ++i) {
    CHECK(bytes[i * 2] == 17 && bytes[i * 2 + 1] == expected[i]);
  }
}

void join_and_split() {
  Context context;
  auto stream = context.stream();
  auto whole = context.allocate(60);
  auto a = context.allocate(24);
  auto b = context.allocate(36);
  auto data = TensorView::contiguous(whole, 1, {3, 5, 4}).reverse(1);
  auto left = TensorView::contiguous(a, 1, {3, 2, 4}).reverse(2);
  auto right = TensorView::contiguous(b, 1, {3, 3, 4}).transpose(0, 1);
  auto parts = std::vector<TensorView>{left, right};
  Bytes input(60);
  std::iota(input.begin(), input.end(), 1);
  stream.upload(whole, input.data(), input.size());
  stream.submit(split(parts, 1, data));
  auto lhs = stream.download(a).get();
  auto rhs = stream.download(b).get();
  for (int i = 0; i < 3; ++i) {
    for (int j = 0; j < 5; ++j) {
      for (int k = 0; k < 4; ++k) {
        auto x = input[(i * 5 + 4 - j) * 4 + k];
        if (j < 2) {
          CHECK(lhs[(i * 2 + j) * 4 + 3 - k] == x);
        } else {
          CHECK(rhs[((j - 2) * 3 + i) * 4 + k] == x);
        }
      }
    }
  }
  stream.fill(whole, 0);
  stream.submit(concatenate(data, 1, parts));
  CHECK(stream.download(whole).get() == input);
  auto first = data.slice(1, 0, 2);
  auto second = data.slice(1, 2, 3);
  stream.submit(concatenate(data, 1, {second, first}));
  auto rotated = stream.download(whole).get();
  for (std::size_t i = 0; i < input.size(); ++i) {
    auto base = i / 20 * 20;
    CHECK(rotated[i] == input[base + (i + 12) % 20]);
  }
  THROWS(Code::invalid_argument, split({left, left, data.slice(1, 0, 1)}, 1, data));
  THROWS(Code::invalid_argument, concatenate(data, 1, {}));
  THROWS(Code::invalid_argument, concatenate(data, 1, {left}));
  THROWS(Code::invalid_argument, concatenate(data, 1, {right, right}));
}

Bytes encoded(std::initializer_list<std::int64_t> indices, std::size_t bytes) {
  Bytes result;
  for (auto index : indices) {
    for (std::size_t i = 0; i < bytes; ++i) {
      result.push_back(static_cast<std::uint64_t>(index) >> (8 * i));
    }
  }
  return result;
}

void indexing(IndexWidth width) {
  Context context;
  auto stream = context.stream();
  auto source = context.allocate(40);
  auto target = context.allocate(32);
  auto a = TensorView::contiguous(source, 2, {2, 5, 2}).reverse(1);
  auto b = TensorView::contiguous(target, 2, {4, 2, 2}).transpose(0, 1).reverse(2);
  std::size_t bytes = width == IndexWidth::i32 ? 4 : 8;
  auto index = context.allocate(4 * bytes);
  AxisIndex selection{index, width, true};
  Bytes initial(40);
  std::iota(initial.begin(), initial.end(), 1);
  auto indices = encoded({-5, 2, 2, -1}, bytes);
  Graph graph;
  auto set = graph.add(Command::upload(index, indices.data(), indices.size()));
  graph.add(Command::upload(source, initial.data(), initial.size()));
  graph.add(gather(b, a, 1, selection));
  auto exec = graph.instantiate({HazardPolicy::infer});
  CHECK(exec.launch(stream).wait().ok());
  auto gathered = stream.download(target).get();
  std::size_t chosen[] = {4, 2, 2, 0};
  for (std::size_t i = 0; i < 2; ++i) {
    for (std::size_t j = 0; j < 4; ++j) {
      for (std::size_t k = 0; k < 4; ++k) {
        CHECK(gathered[(j * 2 + i) * 4 + (k ^ 2)] == initial[(i * 5 + chosen[j]) * 4 + k]);
      }
    }
  }
  auto bad = encoded({0, 1, 2, 5}, bytes);
  exec.update(1, {{set, Command::upload(index, bad.data(), bad.size())}});
  stream.fill(target, 42);
  auto failure = exec.launch(stream);
  CHECK(failure.wait().cause == Code::out_of_range);
  stream.reset();
  CHECK(stream.download(target).get() == Bytes(32, 42));
  auto minimum = width == IndexWidth::i32 ? INT32_MIN : INT64_MIN;
  bad = encoded({1, -2, minimum, -1}, bytes);
  stream.upload(index, bad.data(), bad.size());
  CHECK(stream.submit(gather(b, a, 1, selection)).wait().status == Code::out_of_range);
  stream.reset();
  CHECK(stream.download(target).get() == Bytes(32, 42));
  stream.upload(index, indices.data(), indices.size());
  CHECK(stream.submit(gather(b, a, 1, {index, width, false})).wait().status == Code::out_of_range);
  stream.reset();
  Bytes updates(32);
  std::iota(updates.begin(), updates.end(), 71);
  stream.upload(target, updates.data(), updates.size());
  auto duplicate = stream.submit(scatter(a, b, 1, selection));
  CHECK(duplicate.wait().status == Code::invalid_argument);
  CHECK(duplicate.message().find("duplicate") != std::string::npos);
  stream.reset();
  CHECK(stream.download(source).get() == initial);
  for (auto policy : {DuplicatePolicy::keep_first, DuplicatePolicy::keep_last}) {
    auto expected = initial;
    for (std::size_t i = 0; i < 2; ++i) {
      for (std::size_t j = 0; j < 4; ++j) {
        if (j == (policy == DuplicatePolicy::keep_first ? 2 : 1)) {
          continue;
        }
        for (std::size_t k = 0; k < 4; ++k) {
          expected[(i * 5 + chosen[j]) * 4 + k] = updates[(j * 2 + i) * 4 + (k ^ 2)];
        }
      }
    }
    stream.submit(scatter(a, b, 1, selection, policy));
    CHECK(stream.download(source).get() == expected);
  }
  THROWS(Code::invalid_argument, scatter(a, b, 1, selection, static_cast<DuplicatePolicy>(99)));
  THROWS(Code::invalid_argument, gather(b, a, 1, {index, static_cast<IndexWidth>(99)}));
  THROWS(Code::invalid_argument, gather(b, a, 1, {index.slice(0, 2), width}));
  THROWS(Code::invalid_argument, gather(b, a, 0, selection));
  THROWS(Code::out_of_range, gather(b, a, 3, selection));
}

int map_reference(int x, int size, Padding mode) {
  if (x >= 0 && x < size) {
    return x;
  }
  if (mode == Padding::constant) {
    return -1;
  }
  if (mode == Padding::edge || size == 1) {
    return std::clamp(x, 0, size - 1);
  }
  if (mode == Padding::circular) {
    return (x % size + size) % size;
  }
  while (x < 0 || x >= size) {
    if (x < 0) {
      x = -x - (mode == Padding::symmetric);
    } else {
      x = 2 * size - x - (mode == Padding::symmetric ? 1 : 2);
    }
  }
  return x;
}

void padding() {
  Context context;
  auto stream = context.stream();
  auto source = context.allocate(18);
  auto target = context.allocate(3 * 17 * 19 * 3);
  auto a = TensorView::contiguous(source, 3, {1, 2, 3});
  auto b = TensorView::contiguous(target, 3, {3, 17, 19}).reverse(2);
  Bytes input(18);
  std::iota(input.begin(), input.end(), 1);
  stream.upload(source, input.data(), input.size());
  for (auto mode : {Padding::constant, Padding::edge, Padding::reflect,
                    Padding::symmetric, Padding::circular}) {
    Bytes fill;
    if (mode == Padding::constant) {
      fill = {90, 75, 33};
    }
    stream.submit(pad_tensor(b, a, {1, 8, 7}, mode, fill));
    auto padded = stream.download(target).get();
    for (int i = 0; i < 3; ++i) {
      for (int j = 0; j < 17; ++j) {
        for (int k = 0; k < 19; ++k) {
          auto batch = map_reference(i - 1, 1, mode);
          auto row = map_reference(j - 8, 2, mode);
          auto col = map_reference(18 - k - 7, 3, mode);
          for (int c = 0; c < 3; ++c) {
            auto expected = batch < 0 || row < 0 || col < 0 ? fill[c] : input[(row * 3 + col) * 3 + c];
            CHECK(padded[((i * 17 + j) * 19 + k) * 3 + c] == expected);
          }
        }
      }
    }
  }
  THROWS(Code::invalid_argument, pad_tensor(b, a, {0, 0}));
  THROWS(Code::invalid_argument, pad_tensor(b, a, {0, 0, 17}));
  THROWS(Code::invalid_argument, pad_tensor(a, b, {0, 0, 0}));
  THROWS(Code::invalid_argument, pad_tensor(b, a, {0, 0, 0}, Padding::edge, {1}));
  THROWS(Code::invalid_argument, pad_tensor(b, a, {0, 0, 0}, Padding::constant, {1}));
  THROWS(Code::invalid_argument, pad_tensor(b, a, {0, 0, 0}, static_cast<Padding>(100)));
}

void snapshot_indices() {
  Context context;
  auto stream = context.stream();
  auto data = context.allocate(16);
  auto view = TensorView::contiguous(data, 4, {4});
  auto indices = encoded({3, 2, 0, 1}, 4);
  stream.upload(data, indices.data(), indices.size());
  CHECK(stream.submit(gather(view, view, 0, {data})).wait().ok());
  CHECK(stream.download(data).get() == encoded({1, 0, 3, 2}, 4));
  CHECK(stream.submit(scatter(view, view, 0, {data})).wait().ok());
  CHECK(stream.download(data).get() == encoded({0, 1, 2, 3}, 4));
  THROWS(Code::invalid_argument, Command::copy(data, data));
  THROWS(Code::invalid_argument, Command::host("alias", {{data, Mode::read}, {data, Mode::write}},
                                              [](Arguments&) {}));
}

} // namespace

int main() {
  validation();
  randomized_copies();
  convolution_layout();
  join_and_split();
  indexing(IndexWidth::i32);
  indexing(IndexWidth::i64);
  padding();
  snapshot_indices();
  std::puts("runtime_b2 tensors: PASS");
}
