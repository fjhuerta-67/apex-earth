#include "RmTrackLoader.h"

#include <algorithm>
#include <bit>
#include <charconv>
#include <cmath>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <locale>
#include <set>
#include <sstream>
#include <string_view>
#include <system_error>
#include <utility>

namespace ApexEarth {
namespace {

namespace fs = std::filesystem;

// The compiler writes little-endian float32 and uint32 arrays. Read directly
// into typed buffers rather than aliasing potentially unaligned byte storage.
static_assert(std::endian::native == std::endian::little && sizeof(float) == 4 && sizeof(Vec3f) == 12);
constexpr int kMaxSamples = 250000;  // 500 km at the compiler's 2 m spacing.

bool ValidUtf8(std::string_view text) {
  while (!text.empty()) {
    const unsigned char first = text.front();
    text.remove_prefix(1);
    if (first == 0) return false;
    if (first < 0x80) continue;
    if (first < 0xc2 || first > 0xf4) return false;
    const size_t count = first < 0xe0 ? 1 : first < 0xf0 ? 2 : 3;
    if (text.size() < count) return false;
    const unsigned char second = text.front();
    if ((first == 0xe0 && second < 0xa0) || (first == 0xed && second >= 0xa0) ||
        (first == 0xf0 && second < 0x90) || (first == 0xf4 && second >= 0x90))
      return false;
    for (size_t i = 0; i < count; ++i) {
      if ((text[i] & 0xc0) != 0x80) return false;
    }
    text.remove_prefix(count);
  }
  return true;
}

// The standalone core has no UE or JSON dependency. Consume exactly one JSON
// object, skipping scenery without building a DOM. Never match a nested name
// (roadSegments contains many) or a field embedded in quoted display text.
class MetadataReader {
 public:
  explicit MetadataReader(std::string_view input) : rest_(input) {}

  bool Read(LoadedTrackPackage& pkg) {
    TrackData& td = pkg.track;
    if (!Take("{")) return false;
    std::set<std::string> keys;
    do {
      std::string key;
      if (!String(&key) || keys.size() >= 256 || !keys.insert(key).second || !Take(":")) return false;
      if (!Field(key, pkg)) return false;
    } while (Take(","));
    if (!Take("}") || !Space().empty()) return false;
    for (const char* key : {"id", "name", "originLat", "originLon", "lengthM", "sampleSpacingM", "sampleCount",
                            "baseAltitudeM", "minAltitudeM", "maxAltitudeM", "driveOnRight", "isClosedLoop",
                            "sectorSplitsM", "roughnessSeed", "dominantLanes"}) {
      if (!keys.contains(key)) return false;
    }
    // The compiler rounds length to centimeters and stops at the last whole sample.
    const double tail = td.lengthM - (td.sampleCount - 1) * td.sampleSpacingM;
    return !td.id.empty() && !td.name.empty() && std::abs(td.originLat) <= 90 &&
           std::abs(td.originLon) <= 180 && td.minAltitudeM <= td.baseAltitudeM &&
           td.baseAltitudeM <= td.maxAltitudeM && td.minAltitudeM >= -20000 && td.maxAltitudeM <= 20000 &&
           td.lengthM > 0 && td.lengthM <= 500000 && td.sampleSpacingM >= 0.1 && td.sampleSpacingM <= 100 &&
           tail >= -0.0051 && tail <= td.sampleSpacingM + 0.0051 && !td.sectorSplitsM.empty() &&
           td.sectorSplitsM.back() <= td.lengthM;
  }

 private:
  std::string_view rest_;

  std::string_view Space() {
    while (!rest_.empty() &&
           (rest_.front() == ' ' || rest_.front() == '\t' || rest_.front() == '\r' || rest_.front() == '\n'))
      rest_.remove_prefix(1);
    return rest_;
  }

  bool Take(std::string_view token) {
    if (!Space().starts_with(token)) return false;
    rest_.remove_prefix(token.size());
    return true;
  }

  bool Hex4(uint32_t& code) {
    if (rest_.size() < 4) return false;
    const auto end = rest_.data() + 4;
    const auto result = std::from_chars(rest_.data(), end, code, 16);
    rest_.remove_prefix(4);
    return result.ec == std::errc{} && result.ptr == end;
  }

  // json.dumps emits escaped UTF-16, including surrogate pairs for non-BMP names.
  bool Unicode(std::string* out) {
    uint32_t cp;
    if (!Hex4(cp) || cp == 0) return false;
    if (cp >= 0xd800 && cp <= 0xdbff) {
      if (!rest_.starts_with("\\u")) return false;
      rest_.remove_prefix(2);
      uint32_t low;
      if (!Hex4(low) || low < 0xdc00 || low > 0xdfff) return false;
      cp = 0x10000 + ((cp - 0xd800) << 10) + low - 0xdc00;
    } else if (cp >= 0xdc00 && cp <= 0xdfff)
      return false;
    if (!out) return true;
    if (cp < 0x80) {
      out->push_back(static_cast<char>(cp));
    } else {
      const int shift = cp < 0x800 ? 6 : cp < 0x10000 ? 12 : 18;
      const int lead = shift == 6 ? 0xc0 : shift == 12 ? 0xe0 : 0xf0;
      out->push_back(static_cast<char>(lead | (cp >> shift)));
      for (int i = shift - 6; i >= 0; i -= 6) out->push_back(static_cast<char>(0x80 | ((cp >> i) & 0x3f)));
    }
    return true;
  }

  bool String(std::string* out) {
    if (!Take("\"")) return false;
    while (!rest_.empty()) {
      const char c = rest_.front();
      rest_.remove_prefix(1);
      if (c == '"') return true;
      if (static_cast<unsigned char>(c) < 0x20) return false;
      if (c != '\\') {
        if (out) out->push_back(c);
        continue;
      }
      if (rest_.empty()) return false;
      const char escape = rest_.front();
      rest_.remove_prefix(1);
      if (escape == 'u') {
        if (!Unicode(out)) return false;
      } else {
        const auto pos = std::string_view("\"\\/bfnrt").find(escape);
        if (pos == std::string_view::npos) return false;
        if (out) out->push_back("\"\\/\b\f\n\r\t"[pos]);
      }
    }
    return false;
  }

  bool Digits() {
    const size_t initial = rest_.size();
    while (!rest_.empty() && rest_.front() >= '0' && rest_.front() <= '9') rest_.remove_prefix(1);
    return rest_.size() != initial;
  }

  bool Number(double* out) {
    const auto start = Space();
    if (rest_.starts_with('-')) rest_.remove_prefix(1);
    if (rest_.starts_with('0'))
      rest_.remove_prefix(1);
    else if (!Digits())
      return false;
    if (rest_.starts_with('.')) {
      rest_.remove_prefix(1);
      if (!Digits()) return false;
    }
    if (rest_.starts_with('e') || rest_.starts_with('E')) {
      rest_.remove_prefix(1);
      if (rest_.starts_with('+') || rest_.starts_with('-')) rest_.remove_prefix(1);
      if (!Digits()) return false;
    }
    if (!out) return true;
    // Use the classic locale even on hosts with a decimal comma.
    std::istringstream in(std::string(start.substr(0, start.size() - rest_.size())));
    in.imbue(std::locale::classic());
    return (in >> *out) && std::isfinite(*out);
  }

  bool Integer(int& out, int minValue, int maxValue) {
    double n;
    if (!Number(&n) || n < minValue || n > maxValue || std::trunc(n) != n) return false;
    out = static_cast<int>(n);
    return true;
  }

  bool Boolean(bool& out) {
    out = Take("true");
    return out || Take("false");
  }

  bool SkipValue(int depth) {
    if (depth >= 32 || Space().empty()) return false;
    if (rest_.front() == '"') return String(nullptr);
    const bool object = Take("{");
    if (!object && !Take("[")) return Take("null") || Take("true") || Take("false") || Number(nullptr);
    const char* end = object ? "}" : "]";
    if (Take(end)) return true;
    do {
      if (object && (!String(nullptr) || !Take(":"))) return false;
      if (!SkipValue(depth + 1)) return false;
    } while (Take(","));
    return Take(end);
  }

  bool Field(const std::string& key, LoadedTrackPackage& pkg) {
    auto& td = pkg.track;
    if (key == "id") return String(&td.id);
    if (key == "name") return String(&td.name);
    if (key == "originLat") return Number(&td.originLat);
    if (key == "originLon") return Number(&td.originLon);
    if (key == "lengthM") return Number(&td.lengthM);
    if (key == "sampleSpacingM") return Number(&td.sampleSpacingM);
    if (key == "sampleCount") return Integer(td.sampleCount, 2, kMaxSamples);
    if (key == "baseAltitudeM") return Number(&td.baseAltitudeM);
    if (key == "minAltitudeM") return Number(&td.minAltitudeM);
    if (key == "maxAltitudeM") return Number(&td.maxAltitudeM);
    if (key == "driveOnRight") return Boolean(td.driveOnRight);
    if (key == "isClosedLoop") return Boolean(td.isClosedLoop);
    if (key == "roughnessSeed") return Integer(td.roughnessSeed, 0, 9999);
    if (key == "dominantLanes") return Integer(pkg.dominantLanes, 1, 8);
    if (key == "sectorSplitsM") {
      if (!Take("[")) return false;
      double previous = 0;
      do {
        double split;
        if (!Number(&split) || split <= previous || td.sectorSplitsM.size() >= 1024) return false;
        td.sectorSplitsM.push_back(split);
        previous = split;
      } while (Take(","));
      return Take("]");
    }
    return SkipValue(0);
  }
};

bool ReadMetadata(const fs::path& file, LoadedTrackPackage& pkg) {
  std::ifstream in(file, std::ios::binary | std::ios::ate);
  const std::streamoff size = in.tellg();
  if (size <= 0 || size > 32 * 1024 * 1024) return false;
  std::string text(static_cast<size_t>(size), '\0');
  return in.seekg(0).read(text.data(), size) && ValidUtf8(text) && MetadataReader(text).Read(pkg);
}

template <typename T>
bool ReadArray(std::ifstream& in, std::vector<T>& out, size_t count) {
  out.resize(count);
  return static_cast<bool>(in.read(reinterpret_cast<char*>(out.data()), count * sizeof(T)));
}

Vec3 SampleVector(const float* p) { return {p[0], p[1], p[2]}; }
Vec3 AsVec(const Vec3f& v) { return {v.x, v.y, v.z}; }
bool Unit(const Vec3& v) { return std::abs(v.LengthSq() - 1.0) < 0.001; }

bool ReadSpline(const fs::path& file, TrackData& td) {
  std::ifstream in(file, std::ios::binary | std::ios::ate);
  const size_t count = static_cast<size_t>(td.sampleCount) * kSplineStride;
  if (in.tellg() != static_cast<std::streamoff>(count * sizeof(float)) || !in.seekg(0) ||
      !ReadArray(in, td.samples, count))
    return false;
  for (int i = 0; i < td.sampleCount; ++i) {
    const float* p = td.samples.data() + i * kSplineStride;
    for (int j = 0; j < kSplineStride; ++j) {
      if (!std::isfinite(p[j]) || std::abs(p[j]) > 4.1e7f) return false;
    }
    // The compiler resamples by horizontal arc length; chords shorten at
    // hairpins but consecutive centers cannot coincide or jump far away.
    if (i > 0) {
      const Vec3 step = SampleVector(p + 1) - SampleVector(p + 1 - kSplineStride);
      if ((step.x == 0 && step.z == 0) || step.LengthSq() > 4 * td.sampleSpacingM * td.sampleSpacingM)
        return false;
    }
    if (std::abs(p[13]) > 0.14f || std::abs(p[14]) > 0.24f || std::abs(p[15]) > 0.118f) return false;
    const Vec3 tangent = SampleVector(p + 4), right = SampleVector(p + 7), up = SampleVector(p + 10);
    if (p[0] != static_cast<float>(i * td.sampleSpacingM) || !Unit(tangent) || !Unit(right) || !Unit(up) ||
        up.y <= 0 || (Cross(right, tangent) - up).LengthSq() > 1e-6 || p[16] < 1 || p[16] > 100 || p[17] < 0 ||
        p[17] > 5 || std::trunc(p[17]) != p[17] || p[18] < 0 || p[18] > 0xfff || std::trunc(p[18]) != p[18])
      return false;
    const auto flags = static_cast<uint32_t>(p[18]);
    const auto lanes = flags >> kFlagLanesShift;
    if ((flags & 0xc0u) || lanes == 0 || lanes > 8) return false;
  }
  return true;
}

// Signed area in UE's horizontal plane. Double precision matters for far-away
// points separated by only a few centimeters at the inside of a hairpin.
double Orient(const Vec3f& a, const Vec3f& b, const Vec3f& c) {
  return Cross(AsVec(b) - AsVec(a), AsVec(c) - AsVec(a)).z;
}

bool ReadTerrain(const fs::path& file, LoadedTerrainData& terrain) {
  std::error_code ec;
  if (!fs::exists(file, ec)) return !ec;  // Optional, but never ignore malformed terrain.
  std::ifstream in(file, std::ios::binary | std::ios::ate);
  const std::streamoff size = in.tellg();
  uint32_t header[4];
  if (!in.seekg(0).read(reinterpret_cast<char*>(header), sizeof(header)) ||
      std::memcmp(header, "RMTR", 4) != 0 || header[1] != 1)
    return false;
  const uint32_t vertices = header[2], indices = header[3];
  if (vertices < 3 || vertices > 1800000 || indices < 3 || indices % 3 != 0 || indices > 6 * vertices ||
      size != 16 + 36LL * vertices + 4LL * indices)
    return false;
  if (!ReadArray(in, terrain.verticesCm, vertices) || !ReadArray(in, terrain.normals, vertices) ||
      !ReadArray(in, terrain.colors, vertices) || !ReadArray(in, terrain.indices, indices))
    return false;
  for (size_t i = 0; i < vertices; ++i) {
    auto& pos = terrain.verticesCm[i];
    auto& normal = terrain.normals[i];
    const auto& color = terrain.colors[i];
    if (!(AsVec(pos).LengthSq() < 1e16) || !Unit(AsVec(normal)) || normal.y <= 0 ||
        !(color.x >= 0 && color.x <= 1 && color.y >= 0 && color.y <= 1 && color.z >= 0 && color.z <= 1))
      return false;
    pos = EnuMetersToUeCm(pos.x, pos.y, pos.z);
    normal = EnuDirToUeDir(normal.x, normal.y, normal.z);
  }
  // The Y/Z reflection already converts the compiler's CCW heightfield to UE clockwise.
  for (size_t i = 0; i < indices; i += 3) {
    const uint32_t* tri = terrain.indices.data() + i;
    if (tri[0] >= vertices || tri[1] >= vertices || tri[2] >= vertices ||
        Orient(terrain.verticesCm[tri[0]], terrain.verticesCm[tri[1]], terrain.verticesCm[tri[2]]) >= 0)
      return false;
  }
  return true;
}

struct Section {
  double s;
  Vec3 center, right, up;
  double curvature, halfWidth, paved;
  uint32_t flags;

  explicit Section(const float* p)
      : s(p[0]),
        center(SampleVector(p + 1)),
        right(SampleVector(p + 7)),
        up(SampleVector(p + 10)),
        curvature(p[13]),
        halfWidth(p[16]),
        flags(static_cast<uint32_t>(p[18])) {
    // Keep the same paved shoulders as the reference renderer, outside the driving lanes.
    const double shoulder = DecodeLaneCount(flags) >= 5 ? 64.0 / 1024.0 : 92.0 / 1024.0;
    paved = halfWidth / (1.0 - 2.0 * shoulder);
  }

  Vec3 Point(double lateral, double height = 0) const { return center + right * lateral + up * height; }
};

void Vertex(ProceduralMeshData& mesh, const Vec3& p, const Vec3& normal, double u, double v) {
  mesh.vertices.push_back(EnuMetersToUeCm(p.x, p.y, p.z));
  mesh.normals.push_back(EnuDirToUeDir(normal.x, normal.y, normal.z));
  mesh.uvs.push_back({static_cast<float>(u), static_cast<float>(v)});
}

void Triangle(ProceduralMeshData& mesh, uint32_t a, uint32_t b, uint32_t c) {
  // UE fronts are clockwise. Orient each face against its intended shading
  // normal, including inner edges that reverse on particularly tight bends.
  const Vec3 origin = AsVec(mesh.vertices[a]);
  const Vec3 area = Cross(AsVec(mesh.vertices[b]) - origin, AsVec(mesh.vertices[c]) - origin);
  const Vec3 normal = AsVec(mesh.normals[a]) + AsVec(mesh.normals[b]) + AsVec(mesh.normals[c]);
  const double facing = Dot(area, normal);
  if (facing == 0) return;
  if (facing > 0) std::swap(b, c);
  mesh.indices.insert(mesh.indices.end(), {a, b, c});
}

void Quad(ProceduralMeshData& mesh, uint32_t a, uint32_t b, uint32_t c, uint32_t d) {
  Triangle(mesh, a, b, c);
  Triangle(mesh, b, d, c);
}

void RoadRow(ProceduralMeshData& road, const Section& row) {
  for (double offset : {-row.paved, row.paved}) {
    Vertex(road, row.Point(offset), row.up, offset / 4.0, row.s / 4.0);
  }
}

// Clip paint to the two actual asphalt triangles. Interpolating the centerline
// alone buries paint where banking changes and the road quad isn't planar.
void Paint(ProceduralMeshData& mesh, const Section& a, const Section& b, double fraction, double offset,
           double start, double end) {
  struct UV {
    double across, along;
  };
  const auto point = [&](double s, double side) {
    const double t = (s - a.s) / (b.s - a.s);
    const double x = offset + side * 0.06;  // 12 cm line.
    return UV{
        0.5 + 0.5 * Lerp((fraction * a.halfWidth + x) / a.paved, (fraction * b.halfWidth + x) / b.paved, t), t};
  };
  const UV strip[]{point(start, -1), point(start, 1), point(end, 1), point(end, -1)};
  for (bool second : {false, true}) {
    const auto base = static_cast<uint32_t>(mesh.vertices.size());
    const auto emit = [&](UV p) {
      const double u = p.across, v = p.along;
      const Vec3 surface =
          !second ? a.Point(-a.paved) * (1 - u - v) + a.Point(a.paved) * u + b.Point(-b.paved) * v
                  : b.Point(b.paved) * (u + v - 1) + b.Point(-b.paved) * (1 - u) + a.Point(a.paved) * (1 - v);
      const Vec3 up = Normalize(a.up * (1 - v) + b.up * v);
      Vertex(mesh, surface + up * 0.008, up, u, Lerp(a.s, b.s, v));
    };
    for (int i = 0; i < 4; ++i) {
      const UV p = strip[i], q = strip[(i + 1) % 4];
      const double d = p.across + p.along - 1, e = q.across + q.along - 1;
      if (second ? d >= 0 : d <= 0) emit(p);
      if (d * e < 0) emit({Lerp(p.across, q.across, d / (d - e)), Lerp(p.along, q.along, d / (d - e))});
    }
    for (uint32_t i = base + 2; i < mesh.vertices.size(); ++i) Triangle(mesh, base, i - 1, i);
  }
}

void Markings(LoadedTrackPackage& pkg, const Section& a, const Section& b) {
  const bool oneWay = IsOneWaySegment(a.flags);
  const bool driveRight = pkg.track.driveOnRight;
  const int lanes = DecodeLaneCount(a.flags);
  auto paint = [&](bool yellow, double fraction, double offset) {
    Paint(yellow ? pkg.yellowLinesCm : pkg.whiteLinesCm, a, b, fraction, offset, a.s, b.s);
  };
  paint(oneWay && driveRight, -1, 0.07);
  paint(oneWay && !driveRight, 1, -0.07);
  // Only total lanes are encoded. On odd two-way roads assign the extra lane
  // to the route direction; the opposing divider must still lie BETWEEN lanes.
  const int opposing = driveRight ? lanes / 2 : lanes - lanes / 2;
  for (int lane = 1; lane < lanes; ++lane) {
    const double fraction = 2.0 * lane / lanes - 1.0;
    if (!oneWay && lane == opposing) {
      paint(driveRight, fraction, -0.11);
      paint(driveRight, fraction, 0.11);
      continue;
    }
    // Physical 3 m stripes, 9 m gaps, independent of sample spacing.
    for (double s = 12.0 * std::floor(a.s / 12.0); s < b.s; s += 12.0) {
      const double start = std::max(a.s, s), end = std::min(b.s, s + 3.0);
      if (start < end) Paint(pkg.whiteLinesCm, a, b, fraction, 0, start, end);
    }
  }
}

void Curb(ProceduralMeshData& mesh, const Section& a, const Section& b) {
  const auto base = static_cast<uint32_t>(mesh.vertices.size());
  const double side = a.curvature > 0 ? 1 : -1;
  for (const auto* r : {&a, &b}) {
    const Vec3 normal = Normalize(r->up * 0.70 - r->right * (0.03 * side));
    Vertex(mesh, r->Point(side * (r->halfWidth - 0.05), 0.03), normal, 0, r->s);
    Vertex(mesh, r->Point(side * (r->halfWidth + 0.65), 0.06), normal, 1, r->s);
  }
  Quad(mesh, base, base + 1, base + 2, base + 3);
}

void Barrier(ProceduralMeshData& mesh, const Section& a, const Section& b, double side, bool bridge) {
  const auto base = static_cast<uint32_t>(mesh.vertices.size());
  for (const auto* r : {&a, &b}) {
    const double lateral = side * (r->paved + (bridge ? 0.25 : 0.34));
    const double u = r->s / (bridge ? 4.5 : 3.8);
    const Vec3 inward = r->right * -side;
    Vertex(mesh, r->Point(lateral, bridge ? -1.15 : 0.34), inward, u, 0);
    Vertex(mesh, r->Point(lateral, bridge ? 1.05 : 0.80), inward, u, 1);
  }
  Quad(mesh, base, base + 1, base + 2, base + 3);
}

void TunnelRow(ProceduralMeshData& mesh, const Section& r, bool joinPrevious) {
  constexpr int kArchSteps = 10;
  constexpr double kArchHeight = 3.25;
  const double radius = r.paved + 1.05;
  const auto start = static_cast<uint32_t>(mesh.vertices.size());
  Vertex(mesh, r.Point(-radius, -0.30), r.right, -0.5, r.s / 6.0);
  for (int i = 0; i <= kArchSteps; ++i) {
    const double t = static_cast<double>(i) / kArchSteps;
    const double x = -std::cos(kPi * t), y = std::sin(kPi * t);
    const Vec3 inward = Normalize(r.right * (-x / radius) - r.up * (y / kArchHeight));
    Vertex(mesh, r.Point(x * radius, 2.65 + y * kArchHeight), inward, t * 4.0, r.s / 6.0);
  }
  Vertex(mesh, r.Point(radius, -0.30), r.right * -1, 4.5, r.s / 6.0);
  if (!joinPrevious) return;
  constexpr uint32_t stride = kArchSteps + 3;
  for (uint32_t i = start; i + 1 < start + stride; ++i) Quad(mesh, i - stride, i - stride + 1, i, i + 1);
}

using Ring = std::vector<Vec3f>;

bool SimpleRing(const Ring& ring) {
  const size_t n = ring.size();
  for (size_t i = 0; i < n; ++i) {
    const Vec3f& a = ring[i];
    const Vec3f& b = ring[(i + 1) % n];
    if (a.x == b.x && a.y == b.y) return false;
    for (size_t j = i + 2; j < n; ++j) {
      if ((j + 1) % n == i) continue;
      const Vec3f& c = ring[j];
      const Vec3f& d = ring[(j + 1) % n];
      if (std::max(a.x, b.x) < std::min(c.x, d.x) || std::max(c.x, d.x) < std::min(a.x, b.x) ||
          std::max(a.y, b.y) < std::min(c.y, d.y) || std::max(c.y, d.y) < std::min(a.y, b.y))
        continue;
      if (Orient(a, b, c) * Orient(a, b, d) <= 0 && Orient(c, d, a) * Orient(c, d, b) <= 0) return false;
    }
  }
  return true;
}

void CutSection(std::vector<Ring>& rings, const std::vector<Section>& rows, size_t first, size_t last) {
  // Keep the clipped edge tucked under the asphalt; never open a gap to sky.
  auto edge = [&](size_t i, double side) { return rows[i].Point(side * (rows[i].paved - 0.2)); };
  auto fits = [&](size_t i, size_t j) {
    for (double side : {-1.0, 1.0}) {
      const Vec3 a = edge(i, side), delta = edge(j, side) - a;
      for (size_t k = i + 1; k < j; ++k) {
        const double t = (rows[k].s - rows[i].s) / (rows[j].s - rows[i].s);
        const Vec3 error = edge(k, side) - (a + delta * t);
        if (error.x * error.x + error.z * error.z > 0.01) return false;  // 10 cm maximum deviation.
      }
    }
    return true;
  };
  Ring ring, right;
  for (size_t i = first;;) {
    const Vec3 l = edge(i, -1), r = edge(i, 1);
    ring.push_back(EnuMetersToUeCm(l.x, l.y, l.z));
    right.push_back(EnuMetersToUeCm(r.x, r.y, r.z));
    if (i == last) break;
    size_t j = i + 1;
    while (j < last && rows[j + 1].s - rows[i].s <= 8.0 && fits(i, j + 1)) ++j;
    i = j;
  }
  ring.insert(ring.end(), right.rbegin(), right.rend());
  if (SimpleRing(ring)) {
    rings.push_back(std::move(ring));
  } else if (last > first + 1) {
    const size_t mid = first + (last - first) / 2;
    CutSection(rings, rows, first, mid);
    CutSection(rings, rows, mid, last);
  } else {
    // If even one road quad folds back on itself, use its actual two faces
    // instead of submitting a bow tie to Cesium's polygon triangulator.
    for (size_t i : {0u, 2u}) {
      const double area = Orient(ring[1], ring[3], ring[i]);
      if (area > 0) rings.push_back({ring[1], ring[3], ring[i]});
      if (area < 0) rings.push_back({ring[3], ring[1], ring[i]});
    }
  }
}

void BuildCutouts(LoadedTrackPackage& pkg, const std::vector<Section>& rows) {
  // Adjacent rings share their end caps. Bound both arc length and turn angle
  // so a crossing, closed loop or switchback never creates one huge polygon.
  size_t first = 0;
  for (size_t i = 0; i + 1 < rows.size(); ++i) {
    if ((rows[i].flags | rows[i + 1].flags) & SegmentFlags::Bridge) {
      if (i > first) CutSection(pkg.cutoutsCm, rows, first, i);
      first = i + 1;
    } else if (i > first && (i - first >= 80 || rows[i + 1].s - rows[first].s > 160 ||
                             Dot(rows[i + 1].right, rows[first].right) < 0)) {
      CutSection(pkg.cutoutsCm, rows, first, i);
      first = i;
    }
  }
  if (first + 1 < rows.size()) CutSection(pkg.cutoutsCm, rows, first, rows.size() - 1);
  for (const auto& ring : pkg.cutoutsCm) {
    if (ring.size() > pkg.cesiumCutoutPolygonCm.size()) pkg.cesiumCutoutPolygonCm = ring;
  }
}

}  // namespace

void BuildUe5RoadMeshes(LoadedTrackPackage& pkg) {
  pkg.roadMeshCm = {};
  pkg.curbMeshCm = {};
  pkg.guardrailMeshCm = {};
  pkg.tunnelInnerMeshCm = {};
  pkg.bridgeParapetMeshCm = {};
  pkg.whiteLinesCm = {};
  pkg.yellowLinesCm = {};
  pkg.cutoutsCm.clear();
  pkg.cesiumCutoutPolygonCm.clear();
  pkg.tunnelSpanCount = 0;
  pkg.bridgeSampleCount = 0;

  const TrackData& td = pkg.track;
  const int n = td.sampleCount;
  if (n < 2 || n > kMaxSamples || td.samples.size() != static_cast<size_t>(n) * kSplineStride) return;
  std::vector<Section> rows;
  rows.reserve(n);
  for (int i = 0; i < n; ++i) {
    const float* p = td.samples.data() + i * kSplineStride;
    // Public callers can also supply synthetic tracks, including unencoded lane counts.
    if (!(p[0] >= 0 && p[0] <= 4.1e7 && p[16] > 0 && p[18] >= 0 && p[18] <= 4095) ||
        (i && (p[0] <= rows.back().s || p[0] - rows.back().s > 100)))
      return;
    rows.emplace_back(p);
  }

  auto& road = pkg.roadMeshCm;
  road.vertices.reserve(2 * n);
  road.normals.reserve(2 * n);
  road.uvs.reserve(2 * n);
  road.indices.reserve(6 * (n - 1));
  RoadRow(road, rows.front());
  bool inTunnel = false;
  for (size_t i = 0; i + 1 < rows.size(); ++i) {
    const auto& a = rows[i];
    const auto& b = rows[i + 1];
    const bool bridge = (a.flags & SegmentFlags::Bridge) != 0;
    const bool tunnel = (a.flags & SegmentFlags::Tunnel) != 0;
    if (bridge) ++pkg.bridgeSampleCount;
    RoadRow(road, b);
    const auto base = static_cast<uint32_t>(i * 2);
    Quad(road, base, base + 1, base + 2, base + 3);
    Markings(pkg, a, b);
    if (tunnel) {
      if (!inTunnel) {
        ++pkg.tunnelSpanCount;
        TunnelRow(pkg.tunnelInnerMeshCm, a, false);
      }
      TunnelRow(pkg.tunnelInnerMeshCm, b, true);
    } else {
      if (std::abs(a.curvature) > 0.0085) Curb(pkg.curbMeshCm, a, b);
      if (bridge) {
        for (double side : {-1.0, 1.0}) Barrier(pkg.bridgeParapetMeshCm, a, b, side, true);
      } else {
        if (a.flags & SegmentFlags::GuardrailLeft) Barrier(pkg.guardrailMeshCm, a, b, -1, false);
        if (a.flags & SegmentFlags::GuardrailRight) Barrier(pkg.guardrailMeshCm, a, b, 1, false);
      }
    }
    inTunnel = tunnel;
  }
  if (rows.back().flags & SegmentFlags::Bridge) ++pkg.bridgeSampleCount;
  BuildCutouts(pkg, rows);
}

static fs::path StagePath(const std::string& directory) {
#ifdef __cpp_char8_t
  return fs::path(std::u8string(directory.begin(), directory.end()));
#else
  return fs::u8path(directory);
#endif
}

bool ReadStageSummary(const std::string& directory, std::string& id, std::string& name) {
  LoadedTrackPackage header;
  if (directory.empty() || !ValidUtf8(directory) || !ReadMetadata(StagePath(directory) / "meta.json", header))
    return false;
  id = std::move(header.track.id);
  name = std::move(header.track.name);
  return true;
}

bool LoadRmTrackFromDirectory(const std::string& trackDirPath, LoadedTrackPackage& outPkg,
                              std::string& outError) {
  outPkg = {};
  outError.clear();
  if (trackDirPath.empty() || !ValidUtf8(trackDirPath)) {
    outError = "Expected a nonempty UTF-8 track directory path";
    return false;
  }
  const fs::path dir = StagePath(trackDirPath);
  LoadedTrackPackage pkg;
  if (!ReadMetadata(dir / "meta.json", pkg))
    outError = "Missing or invalid meta.json";
  else if (!ReadSpline(dir / "spline.bin", pkg.track))
    outError = "Missing or invalid spline.bin";
  else if (!ReadTerrain(dir / "terrain.bin", pkg.terrain))
    outError = "Invalid terrain.bin (expected RMTR v1)";
  if (!outError.empty()) {
    outError += " in: " + trackDirPath;
    return false;
  }
  BuildUe5RoadMeshes(pkg);
  outPkg = std::move(pkg);
  return true;
}

}  // namespace ApexEarth
