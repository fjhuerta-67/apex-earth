#pragma once

#include <bit>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <span>
#include <utility>
#include <vector>

namespace ApexEarth {

// APXCAR01: <8sII header, <I8f vertices, u16 indices, fixed 256² atlas.
// APXCAR02: <8sIII header (adds atlas side), same vertices, u32 indices.
// Both use raw BGRA8 sRGB; no strings, paths, scene graphs or compressed data.
struct CarMesh {
  static constexpr size_t kMaxVertices = 16384;
  static constexpr size_t kMaxIndices = 24576;
  static constexpr size_t kSide = 256;
  static constexpr size_t kPixels = kSide * kSide * 4;
  static constexpr size_t kV2MaxVertices = 600000;
  static constexpr size_t kV2MaxIndices = 1200000;
  static constexpr size_t kMaxBytes = 20 + kV2MaxVertices * 36 + kV2MaxIndices * 4 + 2048 * 2048 * 4;

  enum class Finish : uint32_t { Body, Glass, Trim, Chrome, Plate, Headlight, Taillight };
  struct Vertex {
    Finish finish;
    float x, y, z;  // UE axes, units of wheelbase, road at z=0 and axles at x=+/-0.5.
    float nx, ny, nz;
    float u, v;
  };
  uint32_t atlasSide = kSide;
  std::vector<Vertex> vertices;
  std::vector<uint32_t> indices;
  std::vector<uint8_t> bgra;
};

// Recheck even converted files: Saved/CarPacks is user-editable. On failure,
// leave the destination untouched so callers can use the generated body.
inline bool DecodeCarMesh(std::span<const uint8_t> bytes, CarMesh& output) {
  if (bytes.size() < 16 || bytes.size() > CarMesh::kMaxBytes) return false;
  const bool v2 = std::memcmp(bytes.data(), "APXCAR02", 8) == 0;
  if (v2 ? bytes.size() < 20 : std::memcmp(bytes.data(), "APXCAR01", 8) != 0) return false;
  auto word = [&](size_t pos) {
    return uint32_t(bytes[pos]) | (uint32_t(bytes[pos + 1]) << 8) |
           (uint32_t(bytes[pos + 2]) << 16) | (uint32_t(bytes[pos + 3]) << 24);
  };
  const size_t vertexCount = word(8), indexCount = word(12);
  const size_t headerSize = v2 ? 20 : 16;
  const size_t side = v2 ? word(16) : CarMesh::kSide;
  // Bound every factor before arithmetic, allocation, or texture creation.
  if (v2 && side != 512 && side != 1024 && side != 2048) return false;
  if (vertexCount < 3 || vertexCount > (v2 ? CarMesh::kV2MaxVertices : CarMesh::kMaxVertices) ||
      indexCount < 3 || indexCount > (v2 ? CarMesh::kV2MaxIndices : CarMesh::kMaxIndices) ||
      indexCount % 3 != 0 ||
      headerSize + vertexCount * 36 + indexCount * (v2 ? 4 : 2) + side * side * 4 != bytes.size()) return false;

  CarMesh mesh;
  mesh.atlasSide = static_cast<uint32_t>(side);
  mesh.vertices.reserve(vertexCount);
  mesh.indices.reserve(indexCount);
  size_t cursor = headerSize;
  bool allFinite = true;
  auto scalar = [&]() {
    const uint32_t bits = word(cursor);
    cursor += 4;
    // Reject non-finite IEEE-754 words before floating-point operations, even
    // on builds where fast-math optimizations assume finite inputs.
    if ((bits & 0x7f800000U) == 0x7f800000U) {
      allFinite = false;
      return 0.f;
    }
    return std::bit_cast<float>(bits);
  };
  for (size_t i = 0; i < vertexCount; ++i) {
    const auto slot = word(cursor);
    if (slot > static_cast<uint32_t>(CarMesh::Finish::Taillight)) return false;
    cursor += 4;
    CarMesh::Vertex v{static_cast<CarMesh::Finish>(slot), scalar(), scalar(), scalar(),
                      scalar(), scalar(), scalar(), scalar(), scalar()};
    if (!allFinite) return false;
    const double n = double(v.nx) * v.nx + double(v.ny) * v.ny + double(v.nz) * v.nz;
    if (!(std::abs(v.x) <= 1.5f && std::abs(v.y) <= 1.f && v.z >= -.15f && v.z <= 1.5f &&
          n > .96f && n < 1.041f && std::abs(v.u) <= 8.f && std::abs(v.v) <= 8.f)) return false;
    mesh.vertices.push_back(v);
  }
  bool hasBody = false;
  for (size_t i = 0; i < indexCount; i += 3) {
    for (size_t j = 0; j < 3; ++j) {
      const uint32_t index = v2 ? word(cursor) : (uint32_t(bytes[cursor]) | (uint32_t(bytes[cursor + 1]) << 8));
      cursor += v2 ? 4 : 2;
      if (index >= vertexCount) return false;
      mesh.indices.push_back(index);
    }
    const auto& a = mesh.vertices[mesh.indices[i]];
    const auto& b = mesh.vertices[mesh.indices[i + 1]];
    const auto& c = mesh.vertices[mesh.indices[i + 2]];
    if (a.finish != b.finish || a.finish != c.finish) return false;
    const double x = (b.y - a.y) * (c.z - a.z) - (b.z - a.z) * (c.y - a.y);
    const double y = (b.z - a.z) * (c.x - a.x) - (b.x - a.x) * (c.z - a.z);
    const double z = (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
    if (x == 0 && y == 0 && z == 0) return false;
    hasBody |= a.finish == CarMesh::Finish::Body;
  }
  if (!hasBody) return false;
  mesh.bgra.assign(bytes.data() + cursor, bytes.data() + bytes.size());
  output = std::move(mesh);
  return true;
}
}  // namespace ApexEarth
