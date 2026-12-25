#pragma once

#include <cmath>
#include <limits>

#include "ApexTypes.h"

namespace ApexEarth {

struct SurfaceProps {
  double grip;
  double rolling;
  double roughAmp;
};

inline SurfaceProps GetSurfaceProps(SurfaceType s) {
  switch (s) {
    case SurfaceType::AsphaltSmooth: return {1.00, 0.013, 0.0012};
    case SurfaceType::AsphaltRough:  return {0.92, 0.017, 0.0045};
    case SurfaceType::RumbleStrip:   return {0.88, 0.022, 0.0080};
    case SurfaceType::Shoulder:      return {0.80, 0.026, 0.0060};
    case SurfaceType::Gravel:        return {0.64, 0.055, 0.0140};
    case SurfaceType::Grass:         return {0.52, 0.075, 0.0180};
  }
  return {1.00, 0.013, 0.0012};
}

inline double EvaluateRoadMicroRoughness(double s, double n, SurfaceType surface, uint32_t flags, int seed) {
  const double amp = GetSurfaceProps(surface).roughAmp;
  const double p = s + static_cast<double>(seed) * 13.7;
  double h = amp * (0.60 * std::sin(p * 0.16 + n * 0.25) +
                    0.28 * std::sin(p * 0.45 - n * 0.60 + 1.3) +
                    0.12 * std::sin(p * 1.15 + n * 1.20 + 2.7));
  if (surface == SurfaceType::RumbleStrip) {
    h += 0.006 * std::sin((s * 2.0 * kPi) / 0.65);
  }
  if ((flags & SegmentFlags::Bridge) != 0u) {
    double mod = std::fmod(s, 28.0);
    if (mod < 0.0) mod += 28.0;
    if (mod < 0.5) {
      h -= 0.006 * std::sin((mod / 0.5) * kPi);
    }
  }
  return h;
}

class APEXEARTHCORE_API TrackQuery {
 public:
  TrackData track;

  TrackQuery() = default;
  explicit TrackQuery(TrackData inTrack) : track(std::move(inTrack)) {}

  // Compiled routes reserve run-out after their last timing gate. Synthetic
  // tracks without gates finish at the geometric endpoint instead.
  double FinishS() const {
    return track.sectorSplitsM.empty() ? track.lengthM : track.sectorSplitsM.back();
  }

  SampledSplinePoint SampleAtS(double s) const {
    SampledSplinePoint out{};
    if (!HasSamples()) {
      return out;
    }
    double clampedS = s;
    if (track.isClosedLoop && track.lengthM > 0.0) {
      clampedS = std::fmod(s, track.lengthM);
      if (clampedS < 0.0) clampedS += track.lengthM;
    } else {
      clampedS = Clamp(s, 0.0, track.lengthM);
    }

    const double fIdx = clampedS / track.sampleSpacingM;
    const int i0 = static_cast<int>(Clamp(std::floor(fIdx), 0.0, static_cast<double>(track.sampleCount - 2)));
    const int i1 = i0 + 1;
    const double t = Clamp(fIdx - static_cast<double>(i0), 0.0, 1.0);
    const size_t o0 = static_cast<size_t>(i0 * kSplineStride);
    const size_t o1 = static_cast<size_t>(i1 * kSplineStride);
    const float* sm = track.samples.data();

    out.s = clampedS;
    out.x = Lerp(sm[o0 + 1], sm[o1 + 1], t);
    out.y = Lerp(sm[o0 + 2], sm[o1 + 2], t);
    out.z = Lerp(sm[o0 + 3], sm[o1 + 3], t);
    out.tx = Lerp(sm[o0 + 4], sm[o1 + 4], t);
    out.ty = Lerp(sm[o0 + 5], sm[o1 + 5], t);
    out.tz = Lerp(sm[o0 + 6], sm[o1 + 6], t);
    out.rx = Lerp(sm[o0 + 7], sm[o1 + 7], t);
    out.ry = Lerp(sm[o0 + 8], sm[o1 + 8], t);
    out.rz = Lerp(sm[o0 + 9], sm[o1 + 9], t);
    out.ux = Lerp(sm[o0 + 10], sm[o1 + 10], t);
    out.uy = Lerp(sm[o0 + 11], sm[o1 + 11], t);
    out.uz = Lerp(sm[o0 + 12], sm[o1 + 12], t);
    out.curvature = Lerp(sm[o0 + 13], sm[o1 + 13], t);
    out.grade = Lerp(sm[o0 + 14], sm[o1 + 14], t);
    out.bankingRad = Lerp(sm[o0 + 15], sm[o1 + 15], t);
    out.halfWidthM = Lerp(sm[o0 + 16], sm[o1 + 16], t);
    out.surfaceType = static_cast<SurfaceType>(static_cast<int>(std::lround(sm[o0 + 17])));
    out.flags = static_cast<uint32_t>(std::lround(sm[o0 + 18]));

    // The compiler stores uniform stations and may leave less than a sample
    // between the last vertex and lengthM. Continue its tangent over that tail.
    if (i1 == track.sampleCount - 1 && clampedS > sm[o1]) {
      const double tail = clampedS - sm[o1];
      out.x += out.tx * tail;
      out.y += out.ty * tail;
      out.z += out.tz * tail;
    }
    const double uLen = std::sqrt(out.ux * out.ux + out.uy * out.uy + out.uz * out.uz);
    if (uLen > 1e-8) {
      out.ux /= uLen;
      out.uy /= uLen;
      out.uz /= uLen;
    }
    return out;
  }

  double FindClosestS(double wx, double wz, double hintS) const {
    if (!HasSamples()) return 0.0;
    const float* sm = track.samples.data();
    const int hintIdx = static_cast<int>(Clamp(std::round(hintS / track.sampleSpacingM), 0.0, static_cast<double>(track.sampleCount - 1)));
    const int lo = std::max(0, hintIdx - 3);
    const int hi = std::min(track.sampleCount - 1, hintIdx + 3);

    int bestIdx = hintIdx;
    double bestDistSq = std::numeric_limits<double>::infinity();
    for (int i = lo; i <= hi; ++i) {
      const size_t o = static_cast<size_t>(i * kSplineStride);
      const double dx = wx - sm[o + 1];
      const double dz = wz - sm[o + 3];
      const double d2 = dx * dx + dz * dz;
      if (d2 < bestDistSq) {
        bestDistSq = d2;
        bestIdx = i;
      }
    }

    if (bestDistSq > 625.0) {
      const int stride = std::max(1, track.sampleCount / 400);
      for (int i = 0; i < track.sampleCount; i += stride) {
        const size_t o = static_cast<size_t>(i * kSplineStride);
        const double dx = wx - sm[o + 1];
        const double dz = wz - sm[o + 3];
        const double d2 = dx * dx + dz * dz;
        if (d2 < bestDistSq) {
          bestDistSq = d2;
          bestIdx = i;
        }
      }
      const int refLo = std::max(0, bestIdx - stride * 2);
      const int refHi = std::min(track.sampleCount - 1, bestIdx + stride * 2);
      for (int i = refLo; i <= refHi; ++i) {
        const size_t o = static_cast<size_t>(i * kSplineStride);
        const double dx = wx - sm[o + 1];
        const double dz = wz - sm[o + 3];
        const double d2 = dx * dx + dz * dz;
        if (d2 < bestDistSq) {
          bestDistSq = d2;
          bestIdx = i;
        }
      }
    }

    double s = sm[static_cast<size_t>(bestIdx * kSplineStride)];
    for (int iter = 0; iter < 2; ++iter) {
      const SampledSplinePoint sp = SampleAtS(s);
      const double dx = wx - sp.x;
      const double dz = wz - sp.z;
      const double proj = dx * sp.tx + dz * sp.tz;
      const double denom = std::max(0.25, sp.tx * sp.tx + sp.tz * sp.tz);
      s = Clamp(s + proj / denom, 0.0, track.lengthM);
    }
    return s;
  }

  TrackContactResult QueryContact(double wx, double wz, double hintS) const {
    TrackContactResult out{};
    if (!HasSamples()) return out;
    const double s = FindClosestS(wx, wz, hintS);
    const SampledSplinePoint sp = SampleAtS(s);

    const double dx = wx - sp.x;
    const double dz = wz - sp.z;
    const double rHoriz = std::hypot(sp.rx, sp.rz);
    const double rHatX = rHoriz > 1e-8 ? sp.rx / rHoriz : 1.0;
    const double rHatZ = rHoriz > 1e-8 ? sp.rz / rHoriz : 0.0;
    const double n = dx * rHatX + dz * rHatZ;
    const double absN = std::abs(n);

    const double hw = sp.halfWidthM;
    const double rumbleOuter = hw + 0.55;
    const double shoulderOuter = hw + 1.85;
    const double runoffOuter = hw + 4.0;
    const bool isBridgeOrTunnel = (sp.flags & (SegmentFlags::Bridge | SegmentFlags::Tunnel)) != 0u;
    const double barrierOffset = isBridgeOrTunnel ? hw + 1.2 : runoffOuter;

    SurfaceType surface = sp.surfaceType;
    if (absN > hw && absN <= rumbleOuter && static_cast<int>(surface) <= static_cast<int>(SurfaceType::AsphaltRough)) {
      surface = SurfaceType::RumbleStrip;
    } else if (absN > rumbleOuter && absN <= shoulderOuter && static_cast<int>(surface) <= static_cast<int>(SurfaceType::AsphaltRough)) {
      surface = SurfaceType::Shoulder;
    } else if (absN > shoulderOuter) {
      surface = absN > shoulderOuter + 1.1 ? SurfaceType::Grass : SurfaceType::Gravel;
    }

    const double bankingDeltaY = n * std::sin(sp.bankingRad);
    const double crownBlend = Clamp(1.0 - std::abs(sp.bankingRad) / 0.04, 0.0, 1.0);
    const double nCrown = Clamp(n, -hw, hw);
    const double crownCoeff = crownBlend * 0.004 / std::max(hw, 3.0);
    const double crownDeltaY = -crownCoeff * nCrown * nCrown;
    const double runoffDeltaY = absN > shoulderOuter ? (absN - shoulderOuter) * 0.06 : 0.0;
    const double roughM = EvaluateRoadMicroRoughness(s, n, surface, sp.flags, track.roughnessSeed);

    out.groundY = sp.y + bankingDeltaY + crownDeltaY + runoffDeltaY + roughM;
    const double crownSlope = absN < hw ? -2.0 * crownCoeff * nCrown : 0.0;
    out.normal = Normalize({sp.ux - sp.rx * crownSlope, sp.uy - sp.ry * crownSlope, sp.uz - sp.rz * crownSlope});

    if (absN > barrierOffset) {
      out.barrierPenetrationM = absN - barrierOffset;
      const double sign = n >= 0.0 ? -1.0 : 1.0;
      out.barrierNormalX = rHatX * sign;
      out.barrierNormalZ = rHatZ * sign;
    }

    const SurfaceProps props = GetSurfaceProps(surface);
    out.valid = true;
    out.s = s;
    out.lateralOffsetM = n;
    out.surfaceType = surface;
    out.gripMultiplier = props.grip;
    out.rollingResistance = props.rolling;
    out.roughnessOffsetM = roughM;
    out.flags = sp.flags;
    return out;
  }

 private:
  bool HasSamples() const {
    return track.sampleCount >= 2 && track.sampleSpacingM > 0.0 && track.lengthM > 0.0 &&
           track.samples.size() >= static_cast<size_t>(track.sampleCount) * kSplineStride;
  }
};

inline TrackData CreateFlatTestTrack(double lengthM = 3000.0, double halfWidthM = 200.0, double altitudeM = 0.0, double grade = 0.0, SurfaceType surface = SurfaceType::AsphaltSmooth) {
  TrackData td;
  td.id = "proving-ground";
  td.name = "Proving Ground";
  td.lengthM = lengthM;
  td.sampleSpacingM = 2.0;
  td.sampleCount = static_cast<int>(lengthM / 2.0) + 1;
  td.baseAltitudeM = altitudeM;
  td.minAltitudeM = altitudeM;
  td.maxAltitudeM = altitudeM;
  td.driveOnRight = true;
  td.isClosedLoop = false;
  td.samples.resize(static_cast<size_t>(td.sampleCount * kSplineStride), 0.0f);

  const double pitch = std::atan(grade);
  const double cosP = std::cos(pitch);
  const double sinP = std::sin(pitch);

  for (int i = 0; i < td.sampleCount; ++i) {
    const double s = i * td.sampleSpacingM;
    const double y = s * sinP;
    const double z = -s * cosP;
    td.minAltitudeM = std::min(td.minAltitudeM, altitudeM + y);
    td.maxAltitudeM = std::max(td.maxAltitudeM, altitudeM + y);
    const size_t o = static_cast<size_t>(i * kSplineStride);
    td.samples[o + 0] = static_cast<float>(s);
    td.samples[o + 1] = 0.0f;
    td.samples[o + 2] = static_cast<float>(y);
    td.samples[o + 3] = static_cast<float>(z);
    td.samples[o + 4] = 0.0f;
    td.samples[o + 5] = static_cast<float>(sinP);
    td.samples[o + 6] = static_cast<float>(-cosP);
    td.samples[o + 7] = 1.0f;
    td.samples[o + 8] = 0.0f;
    td.samples[o + 9] = 0.0f;
    td.samples[o + 10] = 0.0f;
    td.samples[o + 11] = static_cast<float>(cosP);
    td.samples[o + 12] = static_cast<float>(sinP);
    td.samples[o + 13] = 0.0f;
    td.samples[o + 14] = static_cast<float>(grade);
    td.samples[o + 15] = 0.0f;
    td.samples[o + 16] = static_cast<float>(halfWidthM);
    td.samples[o + 17] = static_cast<float>(static_cast<int>(surface));
    td.samples[o + 18] = 0.0f;
  }
  td.sectorSplitsM = {lengthM / 3.0, 2.0 * lengthM / 3.0, lengthM};
  return td;
}

}  // namespace ApexEarth
