// SPDX-License-Identifier: Apache-2.0
#include "cold_pair.hpp"

namespace aigpu::blas::cold {
namespace {

uint32_t crc32(const Image& image) {
  uint32_t crc = UINT32_MAX;
  for (uint8_t byte : image.bytes) {
    crc ^= byte;
    for (unsigned bit = 0; bit < 8; ++bit) {
      crc = (crc >> 1) ^ ((0u - (crc & 1u)) & 0xedb88320u);
    }
  }
  return ~crc;
}

uint16_t read16(const uint8_t* p) {
  return static_cast<uint16_t>(p[0] | (uint16_t{p[1]} << 8));
}

uint32_t read32(const uint8_t* p) {
  return uint32_t{read16(p)} | (uint32_t{read16(p + 2)} << 16);
}

void write32(uint8_t* p, uint32_t value) {
  for (size_t i = 0; i < 4; ++i) {
    p[i] = static_cast<uint8_t>(value >> (8 * i));
  }
}

struct Endpoint {
  uint8_t slot;
  uint8_t descriptor;
  uint8_t install;
  uint8_t write;
  uint8_t read;
  uint8_t close;
  uint32_t epoch;
  uint32_t prepare;
  uint32_t destination;
};

constexpr Endpoint first{1, 0x72, 0, 0x9b, 0x87, 0, 0x15e09031, 0, 0x300};
constexpr Endpoint second{2, 0x24, 0xb5, 0x62, 0x55, 0x88, 0x15e09032, 0x1e2a0beb, 0x340};

bool read_record(const uint8_t* p, Endpoint id, Record& record) {
  if (p[0] != id.slot || p[1] != id.descriptor || p[2] != id.install || p[3] != id.write
      || p[4] != id.read || p[5] != id.close || read16(p + 6) != 0
      || read32(p + 8) != id.epoch || read32(p + 12) != id.prepare
      || read32(p + 16) != id.destination || read32(p + 20) != 0
      || read16(p + 24) != 64 || read16(p + 26) != 0) {
    return false;
  }
  for (size_t i = 0; i < tile_rows * tile_cols; ++i) {
    uint32_t raw = read32(p + 28 + i * 4);
    record.cells[i] = raw <= INT32_MAX ? static_cast<int32_t>(raw) : -1 - static_cast<int32_t>(~raw);
  }
  return true;
}

} // namespace

Member store(const Image& source) {
  Member frame{{0x1f, 0x8b, 8, 0, 0, 0, 0, 0, 0, 0xff, 1, 128, 0, 0x7f, 0xff}};
  for (size_t i = 0; i < image_bytes; ++i) {
    frame.bytes[i + 15] = source.bytes[i];
  }
  write32(frame.bytes + 15 + image_bytes, crc32(source));
  write32(frame.bytes + 19 + image_bytes, image_bytes);
  return frame;
}

Status Plan::create(SignedProduct operands, Plan& plan) {
  Status status = operands.check();
  if (status != Status::ok) {
    return status;
  }
  size_t rows = kernels::ceil_div(operands.m(), tile_rows);
  size_t cols = kernels::ceil_div(operands.n(), tile_cols);
  size_t depth = kernels::ceil_div(operands.k(), tile_depth);
  if (rows > max_tiles / cols || rows * cols > max_tiles / depth) {
    return Status::unsupported;
  }
  size_t bytes = operands.m() * operands.k() + operands.k() * operands.n()
               + operands.m() * operands.n() * sizeof(int32_t);
  if (bytes > max_operand_bytes) {
    return Status::unsupported;
  }
  plan.product_ = operands;
  plan.tiles_ = rows * cols * depth;
  return Status::ok;
}

Cost Plan::cost() const {
  size_t slots = pairs() * 2;
  size_t useful = 2 * product_.m() * product_.n() * product_.k();
  size_t capacity = 2 * slots * tile_rows * tile_cols * tile_depth;
  return {tiles_, slots - tiles_, useful, capacity - useful, slots * stored_bytes, pairs() * response_bytes};
}

Status Plan::locate(size_t slot, Tile& tile) const {
  if (slot >= pairs() * 2) {
    return Status::invalid_argument;
  }
  if (slot == tiles_) {
    tile = {};
    return Status::ok;
  }
  size_t depths = kernels::ceil_div(product_.k(), tile_depth);
  size_t columns = kernels::ceil_div(product_.n(), tile_cols);
  size_t output_index = slot / depths;
  size_t row = output_index / columns * tile_rows;
  size_t col = output_index % columns * tile_cols;
  size_t depth = slot % depths * tile_depth;
  tile = {row, col, depth,
          kernels::minimum(tile_rows, product_.m() - row),
          kernels::minimum(tile_cols, product_.n() - col),
          kernels::minimum(tile_depth, product_.k() - depth)};
  return Status::ok;
}

Status Plan::pack(size_t slot, Image& image) const {
  Tile tile;
  Status status = locate(slot, tile);
  if (status != Status::ok) {
    return status;
  }
  Image packed{};
  for (size_t k = 0; k < tile.depth; ++k) {
    size_t lane = (k / 8) * 64 + k % 8;
    size_t at = tile.first_depth + k;
    for (size_t row = 0; row < tile.rows; ++row) {
      packed.bytes[lane + 8 * row] = static_cast<uint8_t>(product_.a(tile.first_row + row, at));
    }
    for (size_t col = 0; col < tile.cols; ++col) {
      packed.bytes[lane + 32 + 8 * col] = static_cast<uint8_t>(product_.b(at, tile.first_col + col));
    }
  }
  image = packed;
  return Status::ok;
}

Status decode_pair(Span<const uint8_t> bytes, Results& output) {
  if (bytes.size != response_bytes || bytes.check(response_bytes) != Status::ok) {
    return Status::malformed;
  }
  constexpr char magic[] = "DXARSLT1";
  for (size_t i = 0; i < sizeof(magic) - 1; ++i) {
    if (bytes[i] != static_cast<uint8_t>(magic[i])) {
      return Status::malformed;
    }
  }
  const uint8_t* p = bytes.data;
  Results result;
  if (read16(p + 8) != 1 || read16(p + 10) != 2 || read32(p + 12) != 92
      || !read_record(p + 16, first, result.first)
      || !read_record(p + 108, second, result.second)) {
    return Status::malformed;
  }
  output = result;
  return Status::ok;
}

Status Reduction::begin(Plan plan, uint64_t generation, Span<int32_t> workspace) {
  if (generation_ != 0) {
    return Status::wrong_order;
  }
  if (plan.pairs() == 0 || generation == 0) {
    return Status::invalid_argument;
  }
  size_t count = plan.workspace_cells();
  Status status = workspace.check(count);
  if (status != Status::ok) {
    return status;
  }
  if (plan.operands().overlaps(workspace.region(count))) {
    return Status::overlap;
  }
  plan_ = plan;
  generation_ = generation;
  accum_ = kernels::contiguous(workspace, plan.operands().m(), plan.operands().n());
  for (size_t i = 0; i < count; ++i) {
    workspace[i] = 0;
  }
  return Status::ok;
}

Status Reduction::ready() const {
  if (failure_.reason != Status::ok) {
    return failure_.reason;
  }
  if (generation_ == 0 || paid_ != plan_.pairs()) {
    return Status::incomplete;
  }
  return Status::ok;
}

Status Reduction::issue(size_t pair, Request& request) {
  if (failure_.reason != Status::ok) {
    return failure_.reason;
  }
  if (generation_ == 0 || pair >= plan_.pairs() || issued_.contains(pair)) {
    return Status::wrong_order;
  }
  Image a;
  Image b;
  Status status = plan_.pack(pair * 2, a);
  if (status != Status::ok) {
    return status;
  }
  status = plan_.pack(pair * 2 + 1, b);
  if (status != Status::ok) {
    return status;
  }
  request = {{generation_, static_cast<uint32_t>(pair)}, store(a), store(b)};
  issued_.mark(pair);
  return Status::ok;
}

bool Reduction::valid(Ticket ticket) const {
  return generation_ != 0 && ticket.generation == generation_
      && ticket.pair < plan_.pairs() && issued_.contains(ticket.pair)
      && !received_.contains(ticket.pair);
}

Status Reduction::stop(Ticket ticket, Status status) {
  if (failure_.reason == Status::ok) {
    failure_.ticket = ticket;
    failure_.reason = status;
  }
  return failure_.reason;
}

Status Reduction::reject(Ticket ticket) {
  if (generation_ == 0) {
    return Status::wrong_order;
  }
  return stop(ticket, valid(ticket) ? Status::rejected : Status::wrong_order);
}

Status Reduction::verify(Ticket ticket, size_t slot, const Record& record, Tile& tile) {
  Status status = plan_.locate(slot, tile);
  if (status != Status::ok) {
    return stop(ticket, status);
  }
  SignedProduct product = plan_.operands();
  for (size_t i = 0; i < tile_rows; ++i) {
    for (size_t j = 0; j < tile_cols; ++j) {
      int32_t expected = 0;
      if (i < tile.rows && j < tile.cols) {
        for (size_t p = tile.first_depth; p < tile.first_depth + tile.depth; ++p) {
          expected += product.a(tile.first_row + i, p) * product.b(p, tile.first_col + j);
        }
      }
      int32_t observed = record.cells[i * tile_cols + j];
      if (expected != observed) {
        failure_.slot = slot;
        failure_.row = tile.first_row + i;
        failure_.col = tile.first_col + j;
        failure_.first_depth = tile.first_depth;
        failure_.expected = expected;
        failure_.observed = observed;
        return stop(ticket, Status::rejected);
      }
    }
  }
  return Status::ok;
}

void Reduction::add(Tile tile, const Record& record) {
  // The planner bounds the absolute sum for any subset and arrival order.
  for (size_t i = 0; i < tile.rows; ++i) {
    for (size_t j = 0; j < tile.cols; ++j) {
      accum_(tile.first_row + i, tile.first_col + j) += record.cells[i * tile_cols + j];
    }
  }
}

Status Reduction::receive(Ticket ticket, Span<const uint8_t> response) {
  if (generation_ == 0) {
    return Status::wrong_order;
  }
  if (failure_.reason != Status::ok) {
    return failure_.reason;
  }
  if (!valid(ticket)) {
    return stop(ticket, Status::wrong_order);
  }
  Results records;
  Status status = decode_pair(response, records);
  if (status != Status::ok) {
    return stop(ticket, status);
  }
  Tile a;
  Tile b;
  status = verify(ticket, ticket.pair * 2, records.first, a);
  if (status != Status::ok) {
    return status;
  }
  status = verify(ticket, ticket.pair * 2 + 1, records.second, b);
  if (status != Status::ok) {
    return status;
  }
  add(a, records.first);
  add(b, records.second);
  received_.mark(ticket.pair);
  ++paid_;
  return Status::ok;
}

Status Reduction::finish(Matrix<int32_t> output) const {
  Status status = ready();
  if (status != Status::ok) {
    return status;
  }
  status = plan_.operands().check_output(output);
  if (status != Status::ok) {
    return status;
  }
  if (accum_.region().overlaps(output.region())) {
    return Status::overlap;
  }
  for (size_t row = 0; row < output.rows; ++row) {
    for (size_t col = 0; col < output.cols; ++col) {
      output(row, col) = accum_(row, col);
    }
  }
  return Status::ok;
}

} // namespace aigpu::blas::cold
