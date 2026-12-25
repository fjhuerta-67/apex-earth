#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <limits>
#include <string>
#include <vector>

#include "ApexTrackQuery.h"
#include "RmTrackLoader.h"

namespace {
using namespace ApexEarth;
namespace fs = std::filesystem;

#define REQUIRE(expr)                                             \
  do {                                                            \
    if (!(expr)) {                                                \
      std::cerr << "test_tracks:" << __LINE__ << ": " #expr "\n"; \
      std::exit(1);                                               \
    }                                                             \
  } while (false)

std::string Utf8(const fs::path& path) {
  const auto text = path.u8string();
  return {text.begin(), text.end()};
}

Vec3 V(Vec3f v) { return {v.x, v.y, v.z}; }

void CheckMesh(const ProceduralMeshData& mesh) {
  REQUIRE(mesh.indices.size() % 3 == 0);
  REQUIRE(mesh.normals.size() == mesh.vertices.size());
  REQUIRE(mesh.uvs.size() == mesh.vertices.size());
  for (size_t i = 0; i < mesh.vertices.size(); ++i) {
    REQUIRE(std::isfinite(V(mesh.vertices[i]).LengthSq()));
    REQUIRE(std::abs(V(mesh.normals[i]).LengthSq() - 1.0) < 1e-4);
    REQUIRE(std::isfinite(mesh.uvs[i].x) && std::isfinite(mesh.uvs[i].y));
  }
  for (size_t i = 0; i < mesh.indices.size(); i += 3) {
    const auto a = mesh.indices[i], b = mesh.indices[i + 1], c = mesh.indices[i + 2];
    REQUIRE(std::max({a, b, c}) < mesh.vertices.size());
    const Vec3 n = V(mesh.normals[a]) + V(mesh.normals[b]) + V(mesh.normals[c]);
    const Vec3 area =
        Cross(V(mesh.vertices[b]) - V(mesh.vertices[a]), V(mesh.vertices[c]) - V(mesh.vertices[a]));
    REQUIRE(Dot(area, n) < 0);
  }
}

void CheckRing(const std::vector<Vec3f>& ring) {
  const size_t n = ring.size();
  REQUIRE(n >= 3 && n <= 162);
  double area = 0;
  for (size_t i = 0; i < n; ++i) {
    const Vec3 p = V(ring[i]), u = V(ring[(i + 1) % n]) - p;
    area += Cross(p, u).z;
    REQUIRE(u.x != 0 || u.y != 0);
    for (size_t j = i + 2; j < n; ++j) {
      if ((j + 1) % n == i) continue;
      const Vec3 q = V(ring[j]), v = V(ring[(j + 1) % n]) - q;
      const double determinant = Cross(u, v).z;
      if (determinant == 0) continue;
      const double t = Cross(q - p, v).z / determinant, s = Cross(q - p, u).z / determinant;
      REQUIRE(t < 0 || t > 1 || s < 0 || s > 1);
    }
  }
  REQUIRE(std::abs(area) > 0);
}

void CheckRealRoutes(const fs::path& dir) {
  size_t count = 0;
  REQUIRE(fs::is_directory(dir));
  for (const auto& entry : fs::directory_iterator(dir)) {
    if (!entry.is_directory() || !fs::exists(entry.path() / "meta.json")) continue;
    LoadedTrackPackage pkg;
    std::string error = "stale error";
    if (!LoadRmTrackFromDirectory(Utf8(entry.path()), pkg, error)) std::cerr << error << '\n';
    REQUIRE(error.empty());
    REQUIRE(pkg.track.sampleCount >= 2);
    REQUIRE(pkg.track.name.find("\\u") == std::string::npos);
    REQUIRE(pkg.roadMeshCm.vertices.size() == static_cast<size_t>(pkg.track.sampleCount) * 2);
    REQUIRE(pkg.roadMeshCm.indices.size() == static_cast<size_t>(pkg.track.sampleCount - 1) * 6);
    REQUIRE(!pkg.whiteLinesCm.indices.empty());
    for (const auto* mesh : {&pkg.roadMeshCm, &pkg.curbMeshCm, &pkg.guardrailMeshCm, &pkg.bridgeParapetMeshCm,
                             &pkg.tunnelInnerMeshCm, &pkg.whiteLinesCm, &pkg.yellowLinesCm})
      CheckMesh(*mesh);
    const auto& terrain = pkg.terrain;
    REQUIRE(!terrain.verticesCm.empty() && !terrain.indices.empty());
    REQUIRE(terrain.normals.size() == terrain.verticesCm.size() &&
            terrain.colors.size() == terrain.verticesCm.size());
    REQUIRE(terrain.indices.size() % 3 == 0);
    for (size_t i = 0; i < terrain.indices.size(); i += 3) {
      const auto a = terrain.indices[i], b = terrain.indices[i + 1], c = terrain.indices[i + 2];
      REQUIRE(std::max({a, b, c}) < terrain.verticesCm.size());
      const Vec3 p = V(terrain.verticesCm[a]);
      REQUIRE(Cross(V(terrain.verticesCm[b]) - p, V(terrain.verticesCm[c]) - p).z < 0);
    }
    REQUIRE(!pkg.cutoutsCm.empty() && !pkg.cesiumCutoutPolygonCm.empty());
    for (const auto& ring : pkg.cutoutsCm) CheckRing(ring);
    std::string id, name;
    REQUIRE(ReadStageSummary(Utf8(entry.path()), id, name));
    REQUIRE(id == pkg.track.id && name == pkg.track.name);
    const auto terrainVertices = terrain.verticesCm.size();
    const auto* source = pkg.track.samples.data();
    const auto* rings = pkg.cutoutsCm.data();
    pkg.ReleaseMeshStaging();
    REQUIRE(pkg.terrain.verticesCm.capacity() == 0 && pkg.terrain.indices.capacity() == 0);
    for (const auto* m : {&pkg.roadMeshCm, &pkg.curbMeshCm, &pkg.guardrailMeshCm, &pkg.bridgeParapetMeshCm,
                          &pkg.tunnelInnerMeshCm, &pkg.whiteLinesCm, &pkg.yellowLinesCm})
      REQUIRE(m->vertices.capacity() == 0 && m->indices.capacity() == 0 &&
              m->normals.capacity() == 0 && m->uvs.capacity() == 0);
    REQUIRE(pkg.track.samples.data() == source && pkg.cutoutsCm.data() == rings);
    BuildUe5RoadMeshes(pkg);
    REQUIRE(pkg.roadMeshCm.vertices.size() == size_t(pkg.track.sampleCount) * 2);
    std::cout << pkg.track.name << ": " << terrainVertices << " terrain vertices, "
              << pkg.cutoutsCm.size() << " clipping rings\n";
    ++count;
  }
  REQUIRE(count != 0);
}

TrackData Flat(int lanes, uint32_t flags, bool driveRight = true) {
  auto track = CreateFlatTestTrack(24, 6);
  track.driveOnRight = driveRight;
  for (int i = 0; i < track.sampleCount; ++i) {
    track.samples[i * kSplineStride + 18] = static_cast<float>((lanes << kFlagLanesShift) | flags);
  }
  return track;
}

void CheckGeometry() {
  LoadedTrackPackage pkg;
  for (bool driveRight : {true, false}) {
    pkg.track = Flat(3, SegmentFlags::OneWay, driveRight);
    BuildUe5RoadMeshes(pkg);
    REQUIRE(!pkg.yellowLinesCm.vertices.empty());
    for (const auto& p : pkg.yellowLinesCm.vertices) REQUIRE(driveRight ? p.x < -580 : p.x > 580);
    bool dashLeft = false, dashRight = false, firstEnd = false, secondStart = false;
    for (const auto& p : pkg.whiteLinesCm.vertices) {
      REQUIRE(std::abs(p.z - 0.8) < 1e-4);
      if (std::abs(p.x) > 500) continue;
      REQUIRE(std::abs(std::abs(p.x) - 200) < 7);
      dashLeft |= p.x < 0;
      dashRight |= p.x > 0;
      REQUIRE((-p.y <= 300) || (-p.y >= 1200 && -p.y <= 1500));
      firstEnd |= p.y == -300;
      secondStart |= p.y == -1200;
    }
    REQUIRE(dashLeft && dashRight && firstEnd && secondStart);
    pkg.track = Flat(2, 0, driveRight);
    BuildUe5RoadMeshes(pkg);
    REQUIRE(pkg.yellowLinesCm.vertices.empty() == !driveRight);
    for (const auto& p : pkg.yellowLinesCm.vertices) REQUIRE(std::abs(std::abs(p.x) - 11) < 7);
    const auto& road = pkg.roadMeshCm;
    for (size_t i = 0; i < road.vertices.size(); ++i) {
      REQUIRE(std::abs(road.uvs[i].x * 400 - road.vertices[i].x) < 1e-3);
      REQUIRE(road.uvs[i].y * 400 == -road.vertices[i].y);
    }
  }
  pkg.track = Flat(1, 0);
  BuildUe5RoadMeshes(pkg);
  REQUIRE(pkg.yellowLinesCm.indices.empty());
  for (const auto& p : pkg.whiteLinesCm.vertices) REQUIRE(std::abs(p.x) > 580);
  for (int i = 4; i <= 8; ++i) pkg.track.samples[i * kSplineStride + 18] += SegmentFlags::Bridge;
  BuildUe5RoadMeshes(pkg);
  REQUIRE(pkg.bridgeSampleCount == 5 && !pkg.bridgeParapetMeshCm.indices.empty());
  REQUIRE(pkg.cutoutsCm.size() == 2);
  for (const auto& ring : pkg.cutoutsCm) {
    CheckRing(ring);
    for (const auto& p : ring) REQUIRE(p.y > -800 || p.y < -1600);
  }
  pkg.track = Flat(2, SegmentFlags::Bridge);
  BuildUe5RoadMeshes(pkg);
  REQUIRE(pkg.cutoutsCm.empty() && pkg.cesiumCutoutPolygonCm.empty());

  // Reverse the final road cross-section to force a folded bow-tie projection.
  pkg.track = CreateFlatTestTrack(2, 4);
  pkg.track.samples[kSplineStride + 7] = -1;
  BuildUe5RoadMeshes(pkg);
  REQUIRE(pkg.cutoutsCm.size() == 2);
  for (const auto& ring : pkg.cutoutsCm) CheckRing(ring);
  pkg.track = {};
  BuildUe5RoadMeshes(pkg);
  REQUIRE(pkg.cutoutsCm.empty() && pkg.roadMeshCm.vertices.empty() && pkg.whiteLinesCm.indices.empty());
}

void Write(const fs::path& path, const std::string& bytes) {
  std::ofstream out(path, std::ios::binary);
  REQUIRE(out.write(bytes.data(), bytes.size()));
}

template <typename T>
std::string Set(std::string bytes, size_t offset, T value) {
  REQUIRE(offset + sizeof(value) <= bytes.size());
  std::memcpy(bytes.data() + offset, &value, sizeof(value));
  return bytes;
}

void CheckInputs() {
  auto dir = fs::temp_directory_path() /
             ("rmtrack-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
  dir /= u8"México 暗";
  REQUIRE(fs::create_directories(dir));
  LoadedTrackPackage pkg;
  std::string error;
  auto load = [&] { return LoadRmTrackFromDirectory(Utf8(dir), pkg, error); };
  auto reject = [&](const char* file, const std::string& bytes) {
    Write(dir / file, bytes);
    REQUIRE(!load() && error.find(file) != std::string::npos);
    REQUIRE(pkg.track.samples.empty() && pkg.terrain.verticesCm.empty() && pkg.roadMeshCm.vertices.empty());
  };
  const std::string meta = R"({"nested":[{"name":"wrong"}],"id":"x","name":"M\u00e9xico \ud83d\ude80",
    "originLat":20,"originLon":-99,"lengthM":24.01,"sampleSpacingM":2,"sampleCount":13,
    "baseAltitudeM":3,"minAltitudeM":2,"maxAltitudeM":4,"driveOnRight":true,"isClosedLoop":false,
    "sectorSplitsM":[8,16,24],"roughnessSeed":55,"dominantLanes":2})";
  const auto flat = Flat(2, 0);
  const std::string spline(reinterpret_cast<const char*>(flat.samples.data()),
                           flat.samples.size() * sizeof(float));
  REQUIRE(!load() && error.find("meta.json") != std::string::npos);
  Write(dir / "meta.json", meta);
  REQUIRE(!load() && error.find("spline.bin") != std::string::npos);
  Write(dir / "spline.bin", spline);
  REQUIRE(load() && error.empty() && pkg.terrain.verticesCm.empty());
  REQUIRE(pkg.track.name == "México 🚀" && pkg.track.sectorSplitsM.size() == 3);
  reject("meta.json", meta.substr(0, meta.size() - 1));
  reject("meta.json", meta + "junk");
  reject("meta.json", std::string(meta).replace(meta.find("13"), 2, "-1"));
  reject("meta.json", std::string(meta).replace(meta.find("13"), 2, "1e309"));
  reject("meta.json", std::string(meta).replace(meta.find("13"), 2, "12.5"));
  reject("meta.json", std::string(meta).replace(meta.find("\\ude80"), 6, ""));
  reject("meta.json", std::string(meta).replace(meta.find("8,16,24"), 7, "8,8,24"));
  reject("meta.json", std::string(meta).replace(meta.find("20"), 2, "91"));
  Write(dir / "meta.json", meta);
  reject("spline.bin", spline.substr(0, spline.size() - 1));
  reject("spline.bin", spline + "x");
  const float nan = std::numeric_limits<float>::quiet_NaN();
  reject("spline.bin", Set(spline, 4, nan));
  reject("spline.bin", Set(spline, 7 * 4, 0.0f));
  reject("spline.bin", Set(spline, 16 * 4, -1.0f));
  reject("spline.bin", Set(spline, 18 * 4, 2304.0f));
  reject("spline.bin", Set(spline, kSplineStride * 4, 0.0f));
  reject("spline.bin", Set(spline, 15 * 4, 2.0f));
  reject("spline.bin", Set(spline, (kSplineStride + 3) * 4, 0.0f));
  reject("spline.bin", Set(spline, (kSplineStride + 3) * 4, 4000.0f));
  Write(dir / "spline.bin", spline);

  const uint32_t header[]{1, 3, 3}, indices[]{0, 1, 2};
  const float data[]{0, 0, 0, 0, 0, 1, 1, 0, 0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1};
  std::string terrain = "RMTR";
  terrain.append(reinterpret_cast<const char*>(header), sizeof(header));
  terrain.append(reinterpret_cast<const char*>(data), sizeof(data));
  terrain.append(reinterpret_cast<const char*>(indices), sizeof(indices));
  Write(dir / "terrain.bin", terrain);
  REQUIRE(load() && error.empty() && pkg.terrain.verticesCm[1].y == 100 && pkg.terrain.normals[0].z == 1);
  reject("terrain.bin", "");
  reject("terrain.bin", terrain.substr(0, 15));
  reject("terrain.bin", terrain.substr(0, terrain.size() - 1));
  reject("terrain.bin", terrain + "x");
  reject("terrain.bin", Set(terrain, 0, 'X'));
  reject("terrain.bin", Set(terrain, 4, 2u));
  reject("terrain.bin", Set(terrain, 8, 0xffffffffu));
  reject("terrain.bin", Set(terrain, 12, 2u));
  reject("terrain.bin", Set(terrain, 16, nan));
  reject("terrain.bin", Set(terrain, 16 + 9 * 4, nan));
  reject("terrain.bin", Set(terrain, 16 + 18 * 4, 2.0f));
  reject("terrain.bin", Set(terrain, terrain.size() - 4, 3u));
  REQUIRE(!LoadRmTrackFromDirectory("\xff", pkg, error));
  for (const auto* file : {"meta.json", "spline.bin", "terrain.bin"}) fs::remove(dir / file);
  fs::remove(dir);
  fs::remove(dir.parent_path());
}
}  // namespace

int main(int argc, char** argv) {
  CheckInputs();
  CheckGeometry();
  CheckRealRoutes(argc > 1 ? argv[1] : "../track-compiler/compiled");
  std::cout << "Track loading, malformed bundles, paint, UE winding and cutouts passed\n";
}
