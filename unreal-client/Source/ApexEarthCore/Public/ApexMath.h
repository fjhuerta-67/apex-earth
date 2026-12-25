#pragma once

#include <algorithm>
#include <cmath>

// Allows ApexEarthCore to compile both inside Unreal Engine 5 (UBT) AND standalone with g++/clang++!
#ifndef APEXEARTHCORE_API
#define APEXEARTHCORE_API
#endif

namespace ApexEarth {

constexpr double kPi = 3.14159265358979323846;
constexpr double kDegToRad = kPi / 180.0;
constexpr double kRadToDeg = 180.0 / kPi;

inline double Clamp(double v, double lo, double hi) {
  return v < lo ? lo : (v > hi ? hi : v);
}

inline double Lerp(double a, double b, double t) {
  return a + (b - a) * t;
}

struct Vec3 {
  double x = 0.0;
  double y = 0.0;
  double z = 0.0;

  constexpr Vec3() = default;
  constexpr Vec3(double ix, double iy, double iz) : x(ix), y(iy), z(iz) {}

  double LengthSq() const { return x * x + y * y + z * z; }
  double Length() const { return std::sqrt(LengthSq()); }
};

inline Vec3 operator+(const Vec3& a, const Vec3& b) { return {a.x + b.x, a.y + b.y, a.z + b.z}; }
inline Vec3 operator-(const Vec3& a, const Vec3& b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
inline Vec3 operator*(const Vec3& a, double s) { return {a.x * s, a.y * s, a.z * s}; }

inline double Dot(const Vec3& a, const Vec3& b) {
  return a.x * b.x + a.y * b.y + a.z * b.z;
}

inline Vec3 Cross(const Vec3& a, const Vec3& b) {
  return {
      a.y * b.z - a.z * b.y,
      a.z * b.x - a.x * b.z,
      a.x * b.y - a.y * b.x,
  };
}

inline Vec3 Normalize(const Vec3& v) {
  const double len = v.Length();
  if (len > 1e-12) {
    const double inv = 1.0 / len;
    return {v.x * inv, v.y * inv, v.z * inv};
  }
  return {0.0, 0.0, 0.0};
}

struct Quat {
  double x = 0.0;
  double y = 0.0;
  double z = 0.0;
  double w = 1.0;

  static Quat Identity() { return {0.0, 0.0, 0.0, 1.0}; }
};

inline Quat NormalizeQuat(const Quat& q) {
  const double len = std::sqrt(q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w);
  if (len > 1e-12) {
    const double inv = 1.0 / len;
    return {q.x * inv, q.y * inv, q.z * inv, q.w * inv};
  }
  return Quat::Identity();
}

inline Vec3 RotateVec(const Quat& q, const Vec3& v) {
  // v' = v + 2 * cross(q.xyz, cross(q.xyz, v) + q.w * v)
  const Vec3 u{q.x, q.y, q.z};
  const Vec3 t = Cross(u, v) * 2.0;
  return v + t * q.w + Cross(u, t);
}

inline Vec3 InvRotateVec(const Quat& q, const Vec3& v) {
  const Quat inv{-q.x, -q.y, -q.z, q.w};
  return RotateVec(inv, v);
}

inline Quat IntegrateWorldOmega(const Quat& q, const Vec3& omegaWorld, double dt) {
  const double halfDt = 0.5 * dt;
  const double ox = omegaWorld.x;
  const double oy = omegaWorld.y;
  const double oz = omegaWorld.z;
  // dq = 0.5 * (0, ox, oy, oz) * q
  const Quat next{
      q.x + (ox * q.w + oy * q.z - oz * q.y) * halfDt,
      q.y + (oy * q.w + oz * q.x - ox * q.z) * halfDt,
      q.z + (oz * q.w + ox * q.y - oy * q.x) * halfDt,
      q.w + (-ox * q.x - oy * q.y - oz * q.z) * halfDt,
  };
  return NormalizeQuat(next);
}

/**
 * Builds unit quaternion from right-handed vehicle basis:
 *   right = +X, up = +Y, forward = -Z (so local +Z = -forward)
 */
inline Quat QuatFromBasis(const Vec3& right, const Vec3& up, const Vec3& forward) {
  const double m00 = right.x, m01 = up.x, m02 = -forward.x;
  const double m10 = right.y, m11 = up.y, m12 = -forward.y;
  const double m20 = right.z, m21 = up.z, m22 = -forward.z;

  const double trace = m00 + m11 + m22;
  Quat q;
  if (trace > 0.0) {
    const double s = std::sqrt(trace + 1.0) * 2.0;
    q.w = 0.25 * s;
    q.x = (m21 - m12) / s;
    q.y = (m02 - m20) / s;
    q.z = (m10 - m01) / s;
  } else if (m00 > m11 && m00 > m22) {
    const double s = std::sqrt(1.0 + m00 - m11 - m22) * 2.0;
    q.w = (m21 - m12) / s;
    q.x = 0.25 * s;
    q.y = (m01 + m10) / s;
    q.z = (m02 + m20) / s;
  } else if (m11 > m22) {
    const double s = std::sqrt(1.0 + m11 - m00 - m22) * 2.0;
    q.w = (m02 - m20) / s;
    q.x = (m01 + m10) / s;
    q.y = 0.25 * s;
    q.z = (m12 + m21) / s;
  } else {
    const double s = std::sqrt(1.0 + m22 - m00 - m11) * 2.0;
    q.w = (m10 - m01) / s;
    q.x = (m02 + m20) / s;
    q.y = (m12 + m21) / s;
    q.z = 0.25 * s;
  }
  return NormalizeQuat(q);
}

}  // namespace ApexEarth
