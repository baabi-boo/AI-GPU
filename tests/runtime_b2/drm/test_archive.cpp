// SPDX-License-Identifier: Apache-2.0
#include "checkpoint.hpp"

using namespace test;

namespace {

void bad(Bytes bytes, std::size_t index, unsigned value = 1) {
  bytes.at(index) = static_cast<std::uint8_t>(value);
  REJECT(Code::malformed_data, decoded(resign(std::move(bytes))));
}

void wire() {
  auto lease = reserve();
  auto region = lease.allocate(1, Domain::system);
  Bytes expected{
    'A','I','G','P','U','M','E','M', 1,0, 32,0, 85,0,0,0,
    1,0,0,0, 0,0,0,0, 1,0,0,0, 1,0,0,0,
    1,0,0,0, 0,0,0,0,
    0,0,0,0, 0,0, 1,0, 0,0,0,0, 1,0,0,0, 'x',
    2,0,0,0,
  };
  expected.resize(85);
  expected = resign(expected);
  auto image = decoded(expected);
  VERIFY(!image.object(0).sealed && image.object(0).domain == Domain::system);
  VERIFY(image.read("x") == Bytes(1, 0));
  VERIFY(image.checksum() == crc(expected));
  VERIFY(image.encode() == expected && image.size() == 85);
  VERIFY(Checkpoint::capture(lease, {{"x", region}}).encode() == expected);
  bad(expected, 0, 'Z');
  bad(expected, 8, 2);
  bad(expected, 10, 33);
  bad(expected, 16, 0);
  bad(expected, 20, 2);
  bad(expected, 24, 0);
  bad(expected, 28, 2);
  bad(expected, 32, 0);
  bad(expected, 35, 2);
  bad(expected, 36, 3);
  bad(expected, 37, 2);
  bad(expected, 38);
  bad(expected, 40);
  bad(expected, 44);
  bad(expected, 46, 0);
  bad(expected, 46, 64);
  bad(expected, 48);
  bad(expected, 52, 0);
  bad(expected, 52, 2);
  bad(expected, 56, '.');
  bad(expected, 57, 1);
  bad(expected, 57, 4);
  bad(expected, 58, 1);
  bad(expected, 58, 8);
  bad(expected, 59, 3);
  bad(expected, 60, 2);
  bad(expected, 61);
  bad(expected, 69);
  bad(expected, 78, 17);
  auto extra = expected;
  extra.push_back(0);
  REJECT(Code::malformed_data, decoded(resign(extra)));
  for (std::size_t n = 0; n < expected.size(); ++n) {
    REJECT(Code::malformed_data, Checkpoint::decode(expected.data(), n));
    if (n >= 36) {
      REJECT(Code::malformed_data, decoded(resign(Bytes(expected.begin(), expected.begin() + n))));
    }
  }
  fill(region, 3);
  auto literal = Checkpoint::capture(lease, {{"x", region}}).encode();
  VERIFY(literal.size() == 149 && literal[61] == 1 && literal[77] == 64 && literal[81] == 3);
  bad(literal, 82, 17);
  bad(literal, 81, 0);
  bad(literal, 69);
  literal[36] = 2;
  bad(literal, 57, 0);
}

void aliases() {
  auto lease = reserve();
  auto a = lease.allocate(2 * page - 40, Domain::local);
  auto b = lease.allocate(77, Domain::system);
  auto alias = a.map();
  auto second = b.map(Mode::read);
  auto data = Checkpoint::capture(lease, {{"a", alias}, {"b", second}}).encode();
  constexpr auto first = 48;
  constexpr auto next = 64;
  constexpr auto view = 80;
  constexpr auto other = 97;
  bad(data, 37, 1);
  bad(data, first + 0, 2);
  bad(data, first + 4, 2);
  bad(data, first + 5, 1);
  bad(data, first + 8, 1);
  bad(data, first + 9, 0);
  bad(data, first + 15, 1);
  bad(data, next + 9, 16);
  bad(data, view, 1);
  bad(data, view + 4, 2);
  bad(data, view + 4, 0);
  bad(data, view + 12, 1);
  bad(data, other + 4, 1);
  bad(data, other + 16, 'a');
  bad(data, other + 16, 'A');
  auto transposed = data;
  transposed[view] = 1;
  transposed[first] = 1;
  put(transposed, view + 12, b.size());
  transposed[other] = 0;
  transposed[next] = 0;
  put(transposed, other + 12, a.size());
  REJECT(Code::malformed_data, decoded(resign(transposed)));
}

void streams() {
  auto image = Snapshot{}.capture();
  auto wire = image.encode();
  VERIFY(image.checksum() == crc(wire));
  auto decoded_image = decoded(wire);
  VERIFY(decoded_image.encode() == wire && decoded_image.read("W") == image.read("W"));
  ImageLimits exact{image.totals().storage_bytes, wire.size(), image.views().size()};
  VERIFY(decoded(wire, exact).encode() == wire);
  REJECT(Code::out_of_range, decoded(wire, {exact.storage_bytes - 1}));
  REJECT(Code::out_of_range, decoded(wire, {exact.storage_bytes, wire.size() - 1}));
  REJECT(Code::out_of_range, decoded(wire, {exact.storage_bytes, wire.size(), 7}));
  REJECT(Code::invalid_argument, Checkpoint::decode(nullptr, 8192));
  REJECT(Code::malformed_data, changes(wire));
  for (std::size_t i = 0; i < wire.size(); i += 43) {
    auto damaged = wire;
    damaged[i] ^= 0x20;
    REJECT(Code::malformed_data, decoded(damaged));
  }
  std::stringstream stream;
  image.save(stream);
  image.save(stream);
  VERIFY(Checkpoint::load(stream).encode() == wire);
  VERIFY(Checkpoint::load(stream, exact).encode() == wire);
  REJECT(Code::io_error, Checkpoint::load(stream));
  REJECT(Code::io_error, image.save(stream));
  std::stringstream short_read(stream.str().substr(0, 70));
  REJECT(Code::io_error, Checkpoint::load(short_read));
  std::stringstream errors;
  errors.exceptions(std::ios_base::failbit | std::ios_base::badbit);
  REJECT(Code::io_error, Checkpoint::load(errors));
  REJECT(Code::io_error, image.save(errors));
  put(wire, 12, UINT32_MAX);
  std::stringstream oversized(std::string(wire.begin(), wire.end()));
  REJECT(Code::out_of_range, Checkpoint::load(oversized));
  VERIFY(oversized.tellg() == std::streampos(16));
}

} // namespace

int main() {
  wire();
  aliases();
  streams();
  return pass("canonical image format, checksums, aliases and bounded stream I/O");
}
