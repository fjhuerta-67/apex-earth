#include "ApexCarMesh.h"

#include <cassert>
#include <fstream>
#include <iostream>
#include <iterator>

namespace {
using Bytes = std::vector<uint8_t>;
void Put(Bytes& b, size_t pos, uint32_t word) {
  for (int i = 0; i < 4; ++i) b[pos + i] = static_cast<uint8_t>(word >> (i * 8));
}

Bytes Triangle() {
  Bytes data(16 + 3 * 36 + 6 + ApexEarth::CarMesh::kPixels, 0);
  std::memcpy(data.data(), "APXCAR01", 8);
  Put(data, 8, 3);
  Put(data, 12, 3);
  for (size_t i = 0; i < 3; ++i) {
    const size_t vertex = 16 + i * 36;
    Put(data, vertex + 4, std::bit_cast<uint32_t>(i == 1 ? .5f : 0.f));
    Put(data, vertex + 8, std::bit_cast<uint32_t>(i == 2 ? .5f : 0.f));
    Put(data, vertex + 24, std::bit_cast<uint32_t>(1.f));
  }
  data[126] = 1;
  data[128] = 2;
  data[130] = 93;
  return data;
}

Bytes TriangleV2(uint32_t side, uint32_t verts = 3, uint32_t i0 = 0, uint32_t i1 = 1, uint32_t i2 = 2) {
  Bytes data(20 + size_t(verts) * 36 + 12 + size_t(side) * side * 4, 0);
  std::memcpy(data.data(), "APXCAR02", 8);
  Put(data, 8, verts);
  Put(data, 12, 3);
  Put(data, 16, side);
  for (uint32_t i = 0; i < verts; ++i) {
    const size_t vertex = 20 + size_t(i) * 36;
    Put(data, vertex + 4, std::bit_cast<uint32_t>(i == i1 ? .5f : 0.f));
    Put(data, vertex + 8, std::bit_cast<uint32_t>(i == i2 ? .5f : 0.f));
    Put(data, vertex + 24, std::bit_cast<uint32_t>(1.f));
  }
  const size_t idx = 20 + size_t(verts) * 36;
  Put(data, idx, i0);
  Put(data, idx + 4, i1);
  Put(data, idx + 8, i2);
  data[idx + 12] = 42;
  return data;
}
}  // namespace

int main(int argc, char** argv) {
  using ApexEarth::CarMesh;
  using ApexEarth::DecodeCarMesh;
  CarMesh decoded;
  const auto original = Triangle();
  assert(DecodeCarMesh(original, decoded));
  assert(decoded.vertices.size() == 3 && decoded.indices[2] == 2);
  assert(decoded.vertices[1].x == .5f && decoded.bgra.size() == CarMesh::kPixels && decoded.bgra[0] == 93);
  const auto invalid = [&](size_t offset, uint32_t value) {
    Bytes data = original;
    Put(data, offset, value);
    assert(!DecodeCarMesh(data, decoded));
  };
  invalid(4, 0);  // version
  invalid(8, 0xffffffff);
  invalid(12, 4);
  invalid(16, 7);  // nonexistent finish
  invalid(16, 1);  // face crossing material boundaries
  invalid(20, 0x7fc00000);  // NaN position
  invalid(40, 0);  // missing normal
  invalid(44, 0x7f800000);  // infinite UV
  invalid(124, 0);  // degenerate
  invalid(124, 3);  // out-of-range index
  assert(!DecodeCarMesh({}, decoded));
  assert(!DecodeCarMesh(std::span(original).first(original.size() - 1), decoded));
  assert(!DecodeCarMesh(Bytes(CarMesh::kMaxBytes + 1), decoded));
  assert(decoded.vertices.size() == 3 && decoded.atlasSide == 256 && decoded.bgra.front() == 93);
  // v2 checks: 32-bit indices past 65,535 and valid/invalid atlas sizes.
  const auto v2 = TriangleV2(512, 70000, 69997, 69998, 69999);
  assert(DecodeCarMesh(v2, decoded));
  assert(decoded.atlasSide == 512 && decoded.vertices.size() == 70000 && decoded.indices[2] == 69999);
  assert(decoded.bgra.size() == 512 * 512 * 4 && decoded.bgra[0] == 42);
  for (uint32_t badSide : {0u, 256u, 768u, 4096u}) {
    Bytes bad(20 + 3 * 36 + 12 + size_t(badSide) * badSide * 4, 0);
    std::memcpy(bad.data(), "APXCAR02", 8);
    Put(bad, 8, 3);
    Put(bad, 12, 3);
    Put(bad, 16, badSide);
    assert(!DecodeCarMesh(bad, decoded));
  }
  assert(!DecodeCarMesh(TriangleV2(512, 4, 0, 1, 99), decoded));  // out-of-range u32 index
  assert(decoded.atlasSide == 512 && decoded.vertices.size() == 70000);
  // Optional offline integration check of the actual converter output.
  if (argc == 2) {
    std::ifstream file(argv[1], std::ios::binary | std::ios::ate);
    if (!file || file.tellg() <= 0 || file.tellg() > static_cast<std::streamoff>(CarMesh::kMaxBytes)) return 1;
    const auto length = static_cast<std::streamsize>(file.tellg());
    Bytes bytes(static_cast<size_t>(length));
    file.seekg(0);
    if (!file.read(reinterpret_cast<char*>(bytes.data()), length) || !DecodeCarMesh(bytes, decoded)) return 1;
    std::cout << decoded.vertices.size() << " vertices, " << decoded.indices.size() / 3 << " triangles, "
              << decoded.bgra.size() << " atlas bytes\n";
  }
  std::cout << "Car mesh v1/v2 parsing checks passed\n";
}
