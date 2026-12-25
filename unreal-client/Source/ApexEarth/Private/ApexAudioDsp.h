#pragma once

#include <cmath>
#if defined(_M_X64) || defined(__x86_64__)
#include <pmmintrin.h>
#endif

namespace ApexEarth::VehicleAudio {

// Keep FTZ/DAZ local to the DSP block; restore the caller's floating-point mode.
struct ScopedDsp {
#if defined(_M_X64) || defined(__x86_64__)
  static constexpr unsigned int flush = _MM_FLUSH_ZERO_ON | _MM_DENORMALS_ZERO_ON;
  const unsigned int previous = _mm_getcsr();
  ScopedDsp() { if ((previous & flush) != flush) _mm_setcsr(previous | flush); }
  ~ScopedDsp() { if ((previous & flush) != flush) _mm_setcsr(previous); }
#endif
};

// Explicitly clear long-lived state too, including on non-x86 targets.
inline float QuietZero(float x) { return std::abs(x) < 1.e-18f ? 0.f : x; }

}  // namespace ApexEarth::VehicleAudio
