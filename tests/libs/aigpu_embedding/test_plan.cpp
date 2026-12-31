// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/embedding/launch.hpp"
#include "aigpu_dnn/embedding/program.hpp"
#include "aigpu_dnn/embedding/workspace.hpp"
#include "tensor_fixture.hpp"

#include <cstring>
#include <limits>

namespace {

using namespace tensor_fixture;
namespace e = aigpu::dnn::embedding;

e::Configuration example() {
  e::Configuration config{};
  config.rows = 12;
  config.tokens = 10;
  config.width = 37;
  config.bags = 5;
  config.mode = AIGPU_EMB_MEAN;
  config.flags = AIGPU_EMB_PADDING | AIGPU_EMB_TABLE_GRAD;
  config.padding = 3;
  return config;
}

constexpr uint32_t ids[] = {8, 1, 1, 3, 3, 8, 8, 1, 3, 5};
constexpr uint32_t offsets[] = {0, 4, 4, 5, 8, 10};

void shape_checks() {
  e::Plan plan;
  REQUIRE(!plan.ready());
  REQUIRE(plan.check({}) == Status::wrong_order);
  e::Views views;
  REQUIRE(plan.device_views({}, views) == Status::wrong_order);
  auto config = example();
  REQUIRE(e::Plan::build(config, plan) == Status::ok);
  REQUIRE(plan.ready());
  auto sizes = plan.sizes();
  REQUIRE(sizes.table_bytes == 12 * 37 * 4);
  REQUIRE(sizes.output == 5 * 37);
  REQUIRE(sizes.d_table == 12 * 37 && !sizes.updated && !sizes.row_ids);
  REQUIRE(plan.resident().data_bytes == 10 * 37 * 4);
  REQUIRE(sizes.planning_bytes == sizes.workspace_bytes + plan.resident().data_bytes);
  REQUIRE(sizes.staging_bytes == 4 * (sizes.output + sizes.d_table) + sizeof(e::Counts));
  REQUIRE(sizes.device_bytes == 4 * (2 * sizes.output + sizes.d_table) + sizes.planning_bytes);
  Buffer allocation{4096, sizes.device_bytes};
  REQUIRE(plan.device_views(allocation, views) == Status::ok);
  size_t bytes = 0;
  for (size_t role = 0; role < e::sections; ++role) {
    e::Address part = plan.address(role);
    REQUIRE(part.start == bytes && views.records[role].bytes == part.bytes);
    if (part.bytes) {
      REQUIRE(views.records[role].address == 4096 + bytes);
    }
    bytes += part.bytes;
  }
  REQUIRE(bytes == allocation.bytes && !plan.address(e::sections).bytes);
  allocation.address++;
  REQUIRE(plan.device_views(allocation, views) == Status::misaligned);
  allocation.address = 4096;
  --allocation.bytes;
  REQUIRE(plan.device_views(allocation, views) == Status::insufficient_storage);
  aigpu::blas::device::Engine unopened;
  REQUIRE(e::native::run(unopened, allocation.bytes, config, {}).status == Status::insufficient_storage);
  for (int i = 0; i < 16; ++i) {
    auto bad = config;
    switch (i) {
    case 0:
      bad.width = 0;
      break;
    case 1:
      bad.rows = bad.width = UINT32_MAX;
      break;
    case 2:
      bad.flags |= AIGPU_EMB_WEIGHTED;
      break;
    case 3:
      bad.flags |= AIGPU_EMB_SOURCE;
      break;
    case 4:
      bad.mode = AIGPU_EMB_LOOKUP;
      break;
    case 5:
      bad.bags = 0;
      break;
    case 6:
      bad.padding = bad.rows;
      break;
    case 7:
      bad.flags |= AIGPU_EMB_COLUMNS;
      break;
    case 8:
      bad.flags |= AIGPU_EMB_PACKED;
      bad.format = 30;
      break;
    case 9:
      bad.flags |= AIGPU_EMB_PACKED;
      bad.multiplier = 0;
      break;
    case 10:
      bad.flags |= AIGPU_EMB_RENORM;
      bad.max_norm = 1;
      bad.order = .5f;
      break;
    case 11:
      bad.flags |= AIGPU_EMB_SAMPLE_GRAD;
      break;
    case 12:
      bad.flags = AIGPU_EMB_PADDING | AIGPU_EMB_SPARSE;
      break;
    case 13:
      bad.mode = UINT32_MAX;
      break;
    case 14:
      bad.flags = UINT32_MAX;
      break;
    default:
      bad.epsilon = std::numeric_limits<float>::quiet_NaN();
    }
    REQUIRE(e::Plan::build(bad, plan) != Status::ok);
    auto unchanged = plan.sizes();
    REQUIRE(!std::memcmp(&unchanged, &sizes, sizeof(sizes)));
  }
}

void mapping() {
  e::Routing routing;
  auto request = e::Request{example()};
  REQUIRE(e::Routing::build(request, view(ids), view(offsets), routing) == Status::ok);
  auto index = routing.view();
  REQUIRE(index.count.touched == 4 && index.count.active == 7);
  REQUIRE(index.count.unique == 3 && index.count.empty == 2);
  e::Cursor cursor;
  REQUIRE(cursor.validate() == Status::wrong_order);
  REQUIRE(e::Cursor::open(index, cursor) == Status::ok);
  REQUIRE(cursor.validate() == Status::ok);
  const uint32_t sorted[] = {1, 2, 7, 9, 0, 5, 6, 3, 4, 8};
  for (size_t i = 0; i < request.config.tokens; ++i) {
    size_t position = 0;
    e::Token token;
    REQUIRE(cursor.occurrence(i, position, token) == Status::ok);
    REQUIRE(position == sorted[i] && token.row == ids[sorted[i]]);
    e::Bag bag;
    REQUIRE(cursor.bag(token.bag, bag) == Status::ok);
    REQUIRE(bag.includes(position) && bag.start == offsets[token.bag]);
    e::Group row;
    REQUIRE(cursor.range(token.row, row) == Status::ok);
    REQUIRE(row.row == token.row && row.includes(i) == !request.padding(token.row));
  }
  e::Group row;
  REQUIRE(cursor.range(0, row) == Status::ok && !row.count);
  REQUIRE(cursor.range(11, row) == Status::ok && !row.count);
  REQUIRE(cursor.range(12, row) == Status::invalid_argument);
  REQUIRE(cursor.group(index.count.touched, row) == Status::invalid_argument);
  e::Token token;
  REQUIRE(cursor.token(request.config.tokens, token) == Status::invalid_argument);
  REQUIRE(e::Routing::build(request, {ids, 9}, view(offsets), routing) == Status::insufficient_storage);
  REQUIRE(e::Routing::build(request, view(ids), {offsets, 5}, routing) == Status::insufficient_storage);
  REQUIRE(cursor.validate() == Status::ok);

  auto corrupt = index;
  corrupt.tokens.bytes -= 1;
  REQUIRE(corrupt.check() == Status::insufficient_storage);
  corrupt = index;
  corrupt.bags = index.tokens;
  REQUIRE(corrupt.check() == Status::overlap);
  corrupt = index;
  corrupt.count.empty = 5;
  REQUIRE(corrupt.check() == Status::ok);
  e::Cursor malformed;
  REQUIRE(e::Cursor::open(corrupt, malformed) == Status::ok);
  REQUIRE(malformed.validate() == Status::malformed);
  corrupt.count.active = 0;
  REQUIRE(corrupt.check() == Status::malformed);
  auto bags = index.bags.as<e::Bag>();
  auto groups = index.groups.as<e::Group>();
  auto tokens = index.tokens.as<e::Token>();
  auto order = index.order.as<uint32_t>();
  ++bags[1].active;
  REQUIRE(cursor.validate() == Status::malformed);
  --bags[1].active;
  ++groups[0].start;
  REQUIRE(cursor.validate() == Status::malformed);
  --groups[0].start;
  tokens[6].rank = UINT32_MAX;
  REQUIRE(cursor.validate() == Status::malformed);
  tokens[6].rank = 2;
  order[2] = UINT32_MAX;
  REQUIRE(cursor.validate() == Status::malformed);
  order[2] = 7;
  REQUIRE(cursor.validate() == Status::ok);
}

void pitched(bool columns, uint32_t format) {
  auto config = example();
  config.flags |= AIGPU_EMB_PACKED | AIGPU_EMB_SPARSE;
  config.flags |= columns ? AIGPU_EMB_COLUMNS : 0;
  config.format = format;
  config.multiplier = .5f;
  e::Request request{config};
  e::Routing routing;
  REQUIRE(e::Routing::build(request, view(ids), view(offsets), routing) == Status::ok);
  auto index = routing.view();
  q::Shape shape;
  REQUIRE(request.table_shape(true, shape) == Status::ok);
  Pitched table(shape);
  Pitched upstream({config.bags, config.width, Layout::column_major, {q::Format::bf16}});
  Pitched output({config.bags, config.width, Layout::row_major, {}});
  Pitched gradient({request.capacity(), config.width, Layout::row_major, {}});
  auto values = table.fill(signal(shape.rows * shape.cols, 91));
  auto dy = upstream.fill(signal(request.output_cells(), 84));
  e::Gather gather{index, table.tensor(), {}, output.output(), {}};
  e::TableGradient backward{index, upstream.tensor(), {}, {}, gradient.output()};
  t::Metrics metrics;
  REQUIRE(t::run_host(gather, 23, metrics) == Status::ok);
  REQUIRE(metrics.elements == request.output_cells());
  REQUIRE(t::run_host(backward, 11, metrics) == Status::ok);
  REQUIRE(metrics.elements == request.derivative_cells());
  std::vector<double> result(metrics.elements);
  std::vector<float> pooled(request.output_cells());
  const uint32_t slots[] = {2, 0, 0, 3, 3, 2, 2, 0, 3, 1};
  const uint32_t counts[] = {3, 0, 0, 3, 1};
  for (size_t i = 0; i < config.bags; ++i) {
    for (size_t j = 0; j < config.width; ++j) {
      double total = 0;
      for (size_t pos = offsets[i]; pos < offsets[i + 1]; ++pos) {
        if (ids[pos] == config.padding) {
          continue;
        }
        size_t row = columns ? ids[pos] : slots[pos];
        total += values[row * config.width + j];
        result[slots[pos] * config.width + j] += double(dy[i * config.width + j]) / counts[i];
      }
      pooled[i * config.width + j] = counts[i] ? total / counts[i] : 0;
    }
  }
  output.expect(pooled);
  gradient.expect({result.begin(), result.end()}, 1e-6, 1e-6);
  gather.index.tokens = output.output().data;
  REQUIRE(gather.check() == Status::overlap);
  backward.output.access = t::Access::input;
  REQUIRE(backward.check() != Status::ok);
}

void limits() {
  e::Configuration config{};
  config.rows = 4;
  config.tokens = 4;
  config.width = 2;
  config.flags = AIGPU_EMB_RENORM;
  config.max_norm = 1;
  config.order = 2;
  uint32_t indices[] = {1, 0, 1, 2};
  constexpr float max = 0x1.fffffep127f;
  constexpr float tiny = 0x1p-149f;
  float data[] = {0, 0, max, max, tiny, -tiny, NAN, NAN};
  float output[8]{};
  float updated[8]{};
  uint32_t rows[4]{};
  e::Counts summary{};
  e::Arrays arrays{};
  arrays.table = data;
  arrays.indices = indices;
  arrays.output = output;
  arrays.updated = updated;
  arrays.row_ids = rows;
  arrays.summary = &summary;
  for (float p : {1.f, 2.f, 3.5f, 100000.f, INFINITY}) {
    config.order = p;
    REQUIRE(e::native::host(config, arrays, 3).success());
    double ratio = std::pow(2.0, 1.0 / p);
    NEAR(summary.peak_norm, double(max) * ratio, 0, 4e-15);
    REQUIRE(summary.clipped == 1);
    NEAR(output[0], 1. / ratio, 0, 1e-7);
    REQUIRE(output[0] == output[1] && output[6] == tiny && output[7] == -tiny);
    REQUIRE(rows[0] == 0 && rows[1] == 1 && rows[2] == 2 && rows[3] == UINT32_MAX);
    REQUIRE(updated[6] == 0 && updated[7] == 0);
  }
  e::Plan plan;
  REQUIRE(e::Plan::build(config, plan) == Status::ok);
  e::Workspace workspace;
  REQUIRE(e::Workspace::prepare(plan, arrays, workspace) == Status::ok);
  auto views = workspace.views();
  e::Program program;
  REQUIRE(e::Program::build(plan, workspace.count(), views, program) == Status::ok);
  views[e::replacements] = views[e::destinations];
  REQUIRE(e::Program::build(plan, workspace.count(), views, program) == Status::overlap);
  views[e::destinations].bytes--;
  REQUIRE(e::Program::build(plan, workspace.count(), views, program) == Status::invalid_shape);
  indices[3] = 3;
  output[0] = 55;
  REQUIRE(!e::native::host(config, arrays, 3).success());
  REQUIRE(output[0] == 55);
}

} // namespace

int main() {
  shape_checks();
  mapping();
  limits();
  for (uint32_t format = 0; format <= AIGPU_Q_BF16; ++format) {
    pitched(false, format);
    pitched(true, format);
  }
  return check::done("Embedding routing, pitched encodings and row pullbacks");
}
