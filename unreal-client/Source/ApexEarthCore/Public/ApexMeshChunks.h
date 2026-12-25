#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <map>
#include <utility>
#include <vector>

#include "RmTrackLoader.h"

namespace ApexEarth {

struct MeshChunk {
  // Gather *all* attributes, including globally calculated tangents, by source index.
  // Cross-cell vertices deliberately refer to the same input, not a position weld.
  std::vector<uint32_t> sourceVertices;
  std::vector<uint32_t> indices;  // Local to sourceVertices; input triangle order and winding.
};

// Partition one material layer in the UE XY plane. Assign each triangle whole
// by centroid, so actual bounds can protrude beyond the grid. Cull against the
// component's real bounds, never the nominal cell. Invalid input returns no chunks.
inline std::vector<MeshChunk> PartitionMesh(const std::vector<Vec3f>& vertices,
                                            const std::vector<uint32_t>& indices, double cellMeters) {
  const double cell = 100.0 * cellMeters;
  if (!(cell > 0) || !std::isfinite(cell) || indices.empty() || indices.size() % 3 != 0 ||
      indices.size() > UINT32_MAX || vertices.size() > UINT32_MAX)
    return {};

  struct Bucket {
    std::vector<uint32_t> starts;
    double minX = std::numeric_limits<double>::max(), minY = minX;
    double maxX = -minX, maxY = -minY;

    void Expand(double x, double y) {
      minX = std::min(minX, x);
      minY = std::min(minY, y);
      maxX = std::max(maxX, x);
      maxY = std::max(maxY, y);
    }
  };
  // Occupied cells only: a diagonal or switchback route can span a large, empty map.
  std::map<std::pair<int32_t, int32_t>, Bucket> grid;
  for (size_t i = 0; i < indices.size(); i += 3) {
    double x = 0, y = 0;
    for (size_t j = i; j < i + 3; ++j) {
      if (indices[j] >= vertices.size()) return {};
      const auto& p = vertices[indices[j]];
      if (!std::isfinite(p.z)) return {};
      x += p.x;
      y += p.y;
    }
    const double gx = std::floor((x / 3) / cell), gy = std::floor((y / 3) / cell);
    // Keep one integer of headroom for immediate neighbors. Reject non-finite XY too.
    if (!(std::abs(gx) < INT32_MAX && std::abs(gy) < INT32_MAX)) return {};
    auto& bucket = grid[{static_cast<int32_t>(gx), static_cast<int32_t>(gy)}];
    bucket.starts.push_back(static_cast<uint32_t>(i));
    for (size_t j = i; j < i + 3; ++j) {
      const auto& p = vertices[indices[j]];
      bucket.Expand(p.x, p.y);
    }
  }

  // Avoid a draw per sliver of curb, rail, or terrain along grid boundaries.
  // Merge into the busiest neighbor only if the union still fits one cell in XY.
  constexpr size_t kSparseTriangles = 128;
  for (auto& [key, src] : grid) {
    if (src.starts.size() >= kSparseTriangles) continue;
    Bucket* dst = nullptr;
    for (int dy = -1; dy <= 1; ++dy) {
      for (int dx = -1; dx <= 1; ++dx) {
        auto it = grid.find({key.first + dx, key.second + dy});
        if (it == grid.end()) continue;
        auto& next = it->second;
        if (&next == &src || next.starts.empty() || (dst && next.starts.size() <= dst->starts.size())) continue;
        if (std::max(src.maxX, next.maxX) - std::min(src.minX, next.minX) <= cell &&
            std::max(src.maxY, next.maxY) - std::min(src.minY, next.minY) <= cell)
          dst = &next;
      }
    }
    if (!dst) continue;
    dst->Expand(src.minX, src.minY);
    dst->Expand(src.maxX, src.maxY);
    auto& starts = dst->starts;
    const size_t split = starts.size();
    starts.insert(starts.end(), src.starts.begin(), src.starts.end());
    std::inplace_merge(starts.begin(), starts.begin() + split, starts.end());
    src.starts.clear();
  }

  // One dense scratch table for all cells. Reset only the entries this cell used.
  std::vector<uint32_t> local(vertices.size(), UINT32_MAX);
  std::vector<MeshChunk> chunks;
  chunks.reserve(grid.size());
  for (const auto& [key, bucket] : grid) {
    if (bucket.starts.empty()) continue;
    auto& chunk = chunks.emplace_back();
    chunk.indices.reserve(3 * bucket.starts.size());
    for (uint32_t start : bucket.starts) {
      for (uint32_t j = start; j < start + 3; ++j) {
        const auto source = indices[j];
        if (local[source] == UINT32_MAX) {
          local[source] = static_cast<uint32_t>(chunk.sourceVertices.size());
          chunk.sourceVertices.push_back(source);
        }
        chunk.indices.push_back(local[source]);
      }
    }
    for (uint32_t source : chunk.sourceVertices) local[source] = UINT32_MAX;
  }
  return chunks;
}

}  // namespace ApexEarth
