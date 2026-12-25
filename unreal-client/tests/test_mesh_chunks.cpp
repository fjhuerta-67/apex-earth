#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <string>
#include <vector>

#include "ApexMeshChunks.h"

namespace {
using namespace ApexEarth;
namespace fs = std::filesystem;

#define REQUIRE(expr)                                                  \
  do {                                                                 \
    if (!(expr)) {                                                     \
      std::cerr << "test_mesh_chunks:" << __LINE__ << ": " #expr "\n"; \
      std::exit(1);                                                    \
    }                                                                  \
  } while (false)

Vec3 V(Vec3f v) { return {v.x, v.y, v.z}; }

// Prove a one-to-one mapping to input faces, including duplicate faces, using
// ordered triples (not just counts). A shared source ID gathers identical
// positions, normals, UVs, colors and globally computed tangents on both sides.
size_t CheckPartition(const std::vector<Vec3f>& vertices, const std::vector<uint32_t>& indices,
                      const std::vector<MeshChunk>& chunks) {
  using Face = std::array<uint32_t, 3>;
  std::map<Face, std::vector<size_t>> positions;
  for (size_t i = indices.size(); i > 0; i -= 3) {
    positions[{indices[i - 3], indices[i - 2], indices[i - 1]}].push_back(i);
  }
  size_t copies = 0;
  std::vector<size_t> seen(vertices.size());
  for (size_t i = 0; i < chunks.size(); ++i) {
    const auto& chunk = chunks[i];
    REQUIRE(!chunk.indices.empty() && chunk.indices.size() % 3 == 0);
    for (uint32_t source : chunk.sourceVertices) {
      REQUIRE(source < vertices.size() && seen[source] != i + 1);
      if (seen[source]) ++copies;
      seen[source] = i + 1;
    }
    std::vector<bool> used(chunk.sourceVertices.size());
    size_t previous = 0;
    for (size_t j = 0; j < chunk.indices.size(); j += 3) {
      Face face;
      for (size_t k = 0; k < 3; ++k) {
        const auto local = chunk.indices[j + k];
        REQUIRE(local < chunk.sourceVertices.size());
        used[local] = true;
        face[k] = chunk.sourceVertices[local];
      }
      auto it = positions.find(face);
      REQUIRE(it != positions.end() && it->second.back() > previous);
      previous = it->second.back();
      it->second.pop_back();
      if (it->second.empty()) positions.erase(it);
    }
    REQUIRE(std::find(used.begin(), used.end(), false) == used.end());
  }
  REQUIRE(positions.empty());
  return copies;
}

void CheckBoundaries() {
  // Opposite sides of a negative-to-positive cell boundary. Vertices 1 and
  // 4 are coincident but may have different UVs/normals; never weld them.
  std::vector<Vec3f> v{{-30000, 0, 0}, {0, 100, 0}, {0, -100, 0}, {30000, 0, 0}, {0, 100, 0}};
  const std::vector<uint32_t> f{0, 1, 2, 1, 3, 2, 0, 4, 2, 0, 1, 2};
  auto split = PartitionMesh(v, f, 256);
  REQUIRE(split.size() == 2 && CheckPartition(v, f, split) == 2);
  v[0].x = -1;
  v[3].x = 1;
  auto merged = PartitionMesh(v, f, 256);
  REQUIRE(merged.size() == 1 && CheckPartition(v, f, merged) == 0);
  REQUIRE(PartitionMesh(v, {}, 256).empty());
  REQUIRE(PartitionMesh(v, {0, 1}, 256).empty());
  REQUIRE(PartitionMesh(v, {0, 1, 2, 1, 2, 5}, 256).empty());
  REQUIRE(PartitionMesh(v, f, 0).empty());
  REQUIRE(PartitionMesh(v, f, -1).empty());
  REQUIRE(PartitionMesh(v, f, std::numeric_limits<double>::infinity()).empty());
  v[0].x = std::numeric_limits<float>::quiet_NaN();
  REQUIRE(PartitionMesh(v, f, 256).empty());
}

// All clipping vertices must still match a non-bridge shoulder in the
// reassembled road. The loader insets clipping edges by 20 cm from the pavement.
void CheckCutouts(const LoadedTrackPackage& pkg, const std::vector<MeshChunk>& chunks) {
  const auto& road = pkg.roadMeshCm.vertices;
  std::vector<Vec3> edges;
  for (const auto& chunk : chunks) {
    for (auto source : chunk.sourceVertices) {
      const auto flags = static_cast<uint32_t>(pkg.track.samples[(source / 2) * kSplineStride + 18]);
      if (flags & SegmentFlags::Bridge) continue;
      const auto outer = V(road[source]);
      edges.push_back(outer + Normalize(V(road[source ^ 1]) - outer) * 20);
    }
  }
  std::sort(edges.begin(), edges.end(), [](Vec3 a, Vec3 b) { return a.x < b.x; });
  for (const auto& ring : pkg.cutoutsCm) {
    REQUIRE(ring.size() >= 3);
    for (const auto& p : ring) {
      auto it =
          std::lower_bound(edges.begin(), edges.end(), p.x - 1., [](Vec3 a, double x) { return a.x < x; });
      while (it != edges.end() && it->x <= p.x + 1. && (*it - V(p)).LengthSq() > 1.) ++it;
      REQUIRE(it != edges.end() && (*it - V(p)).LengthSq() <= 1.);
    }
  }
}

struct View {
  Vec3 eye;
  std::array<Vec3, 4> planes;
};

constexpr size_t kViews = 101;
std::vector<View> CockpitViews(const TrackData& track) {
  // Nominal cockpit: 86° horizontal, 16:9, -6° relative to the road, no dynamic sway.
  const double pitch = -6 * kDegToRad;
  const double h = 43 * kDegToRad, v = std::atan(std::tan(h) * 9.0 / 16.0);
  std::vector<View> views;
  for (size_t i = 0; i < kViews; ++i) {
    const size_t row = i * (track.sampleCount - 1) / (kViews - 1);
    const float* s = track.samples.data() + row * kSplineStride;
    const Vec3 position{s[1], s[3], s[2]}, tangent{s[4], s[6], s[5]}, right{s[7], s[9], s[8]},
        up{s[10], s[12], s[11]};
    const Vec3 forward = tangent * std::cos(pitch) + up * std::sin(pitch);
    const Vec3 vertical = up * std::cos(pitch) - tangent * std::sin(pitch);
    views.push_back(
        {position * 100 + up * 130,
         {forward * std::sin(h) - right * std::cos(h), forward * std::sin(h) + right * std::cos(h),
          forward * std::sin(v) - vertical * std::cos(v), forward * std::sin(v) + vertical * std::cos(v)}});
  }
  return views;
}

struct Counts {
  size_t components = 0, vertices = 0, copies = 0, triangles = 0;
  size_t distanceFaces = 0, visibleFaces = 0, visibleComponents = 0;

  void Measure(const std::vector<Vec3f>& verticesCm, const std::vector<uint32_t>& sources, size_t faces,
               const std::vector<View>& views, bool limitDistance) {
    Vec3 lo = V(verticesCm[sources.front()]), hi = lo;
    for (uint32_t i : sources) {
      const auto p = V(verticesCm[i]);
      lo = {std::min(lo.x, p.x), std::min(lo.y, p.y), std::min(lo.z, p.z)};
      hi = {std::max(hi.x, p.x), std::max(hi.y, p.y), std::max(hi.z, p.z)};
    }
    const Vec3 center = (hi + lo) * 0.5, extent = (hi - lo) * 0.5;
    // Center-based distance plus the true box radius, not the nominal cell size.
    const double cutoff = 200000. + extent.Length();
    ++components;
    triangles += faces;
    for (const auto& camera : views) {
      const Vec3 relative = center - camera.eye;
      if (limitDistance && relative.LengthSq() > cutoff * cutoff) continue;
      distanceFaces += faces;
      const auto outside = [&](Vec3 n) {
        const double projectedExtent =
            std::abs(n.x) * extent.x + std::abs(n.y) * extent.y + std::abs(n.z) * extent.z;
        return Dot(relative, n) + projectedExtent < 0;
      };
      if (std::any_of(camera.planes.begin(), camera.planes.end(), outside)) continue;
      visibleFaces += faces;
      ++visibleComponents;
    }
  }

  void Print(size_t routes, int meters) const {
    const double views = routes * kViews;
    std::cout << std::fixed << std::setprecision(2) << "  " << meters << "m: " << components << " components, "
              << triangles << " tris, " << 100. * copies / vertices << "% extra vertices, "
              << 100. * distanceFaces / (triangles * kViews) << "% distance, "
              << 100. * visibleFaces / (triangles * kViews) << "% distance+frustum (" << visibleFaces / views
              << " tris, " << visibleComponents / views << " components/view)\n";
  }
};

void CheckRoutes(const fs::path& root) {
  REQUIRE(fs::is_directory(root));
  std::vector<fs::path> routes;
  for (const auto& entry : fs::directory_iterator(root)) {
    if (entry.is_directory() && fs::exists(entry.path() / "meta.json")) routes.push_back(entry.path());
  }
  REQUIRE(!routes.empty());
  std::sort(routes.begin(), routes.end());
  constexpr int widths[]{0, 256, 512};
  std::array<Counts, 3> all{};
  enum class Layer { Asphalt, Terrain, Detail };
  std::cout << "Modeled only, not FPS: 101 cockpit views/route; 0m = whole layers, 256m = comparison, "
               "512m = default. Frustum-only asphalt and terrain; 2 km + bounds on details.\n";
  for (const auto& route : routes) {
    const auto text = route.u8string();
    LoadedTrackPackage pkg;
    std::string error;
    REQUIRE(LoadRmTrackFromDirectory({text.begin(), text.end()}, pkg, error));
    REQUIRE(!pkg.terrain.indices.empty());
    const auto views = CockpitViews(pkg.track);
    std::array<Counts, 3> samples{};
    auto compare = [&](const auto& positions, const auto& indices, Layer layer) {
      if (indices.empty()) return;
      auto measure = [&](size_t slot, const auto& ids, size_t faces) {
        for (Counts* counts : {&samples[slot], &all[slot]}) {
          // The asphalt must cover Cesium cutouts even for distant chunks.
          counts->Measure(positions, ids, faces, views, layer == Layer::Detail && slot != 0);
        }
      };
      measure(0, indices, indices.size() / 3);
      for (size_t i = 0; i < samples.size(); ++i) {
        size_t copies = 0;
        if (i != 0) {
          const auto chunks = PartitionMesh(positions, indices, widths[i]);
          copies = CheckPartition(positions, indices, chunks);
          if (layer == Layer::Asphalt) CheckCutouts(pkg, chunks);
          for (const auto& chunk : chunks) measure(i, chunk.sourceVertices, chunk.indices.size() / 3);
        }
        for (Counts* counts : {&samples[i], &all[i]}) {
          counts->vertices += positions.size();
          counts->copies += copies;
        }
      }
    };
    for (const auto* mesh : {&pkg.roadMeshCm, &pkg.curbMeshCm, &pkg.guardrailMeshCm, &pkg.bridgeParapetMeshCm,
                             &pkg.tunnelInnerMeshCm, &pkg.whiteLinesCm, &pkg.yellowLinesCm}) {
      compare(mesh->vertices, mesh->indices, mesh == &pkg.roadMeshCm ? Layer::Asphalt : Layer::Detail);
    }
    compare(pkg.terrain.verticesCm, pkg.terrain.indices, Layer::Terrain);
    std::cout << pkg.track.name << '\n';
    for (size_t i = 0; i < samples.size(); ++i) {
      REQUIRE(samples[i].triangles == samples[0].triangles);
      samples[i].Print(1, widths[i]);
    }
  }
  std::cout << "Combined, " << routes.size() << " routes:\n";
  for (size_t i = 0; i < all.size(); ++i) all[i].Print(routes.size(), widths[i]);
}
}  // namespace

int main(int argc, char** argv) {
  CheckBoundaries();
  CheckRoutes(argc > 1 ? argv[1] : "../track-compiler/compiled");
}
