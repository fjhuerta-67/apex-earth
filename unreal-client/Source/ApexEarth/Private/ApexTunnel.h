#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <vector>

#include "ApexAudioDsp.h"

namespace ApexEarth::VehicleAudio {

// One wet-only return for the vehicle submix. No dry copy and no spatializer.
// Init runs once at device setup. The render path never allocates or locks.
class TunnelReturn {
 public:
  void Init(float rate) {
    rate = std::isfinite(rate) ? std::clamp(rate, 16000.f, 192000.f) : 48000.f;
    const float scale = rate / 48000.f;
    auto frames = [scale](float at48k) { return static_cast<int>(at48k * scale + .5f); };
    constexpr float lengths[]{1301.f, 1667.f, 2153.f, 2707.f};
    constexpr float times[]{504.f, 672.f, 1022.4f, 1276.8f, 1968.f, 2256.f};
    for (int i = 0; i < 6; ++i) taps[i] = frames(times[i]);
    used = taps[5];
    for (int i = 0; i < 4; ++i) {
      start[i] = used;
      used += frames(lengths[i]);
      end[i] = used;
    }
    buffer.resize(used);  // Once in the effect's setup, never in Render.
    damping = 1.f - std::pow(.30f, 1.f / scale);
    slew = 1.f / (.012f * rate);
    tailFrames = static_cast<int>(rate * 2.6f);
    highPass.Configure(rate, 68.f, true);
    lowPass.Configure(rate, 5800.f, false);
    Sleep();
  }

  bool Sleeping() const { return !awake; }

  // Interleaved in/out. Stereo reflection pair goes to front L/R only, or
  // folds to mono. A zero target ramps to dry, clears stale tails, then sleeps.
  void Render(const float* input, int inChannels, float* output, int outChannels, int frames, float mix) {
    if (frames <= 0 || outChannels <= 0) return;
    mix = std::isfinite(mix) ? std::clamp(mix, 0.f, 1.f) : 0.f;
    if (!awake && mix == 0.f) {
      std::fill_n(output, frames * outChannels, 0.f);
      return;
    }
    [[maybe_unused]] ScopedDsp scope;
    for (int n = 0; n < frames; ++n, input += inChannels, output += outChannels) {
      float x = input[0];
      if (inChannels > 1) {
        for (int c = 1; c < inChannels; ++c) if (c != 3 || inChannels < 6) x += input[c];  // omit LFE
        x *= .5f;
      }
      if (!std::isfinite(x) || std::abs(x) < 1.e-10f) x = 0.f;
      std::fill_n(output, outChannels, 0.f);
      if (!awake && (x == 0.f || mix == 0.f)) continue;
      awake = true;
      wet += std::clamp(mix - wet, -slew, slew);
      quiet = x == 0.f ? quiet + 1 : 0;
      if (wet == 0.f || quiet >= tailFrames) {
        Sleep();
        continue;
      }
      // Filter once before the linear network rather than twice at its outputs.
      x = lowPass.Step(highPass.Step(x));
      float l = .47f * Tap(0) + .31f * Tap(2) + .18f * Tap(4);
      float r = .47f * Tap(1) + .31f * Tap(3) + .18f * Tap(5);
      buffer[head] = x;
      if (++head == taps[5]) head = 0;

      for (int i = 0; i < 4; ++i) {
        lp[i] = QuietZero(lp[i] + damping * (buffer[cursor[i]] - lp[i]));
      }
      // Householder reflection H = I - 1/2 11^T preserves energy. Feedback
      // stays below unity; per-line low-pass damping darkens the late tail.
      const float halfSum = .5f * (lp[0] + lp[1] + lp[2] + lp[3]);
      constexpr float injection[]{1.f, .75f, -.68f, .52f};
      for (int i = 0; i < 4; ++i) {
        buffer[cursor[i]] = .77f * (lp[i] - halfSum) + x * injection[i];
        if (++cursor[i] == end[i]) cursor[i] = start[i];
      }
      l += .26f * (lp[0] + lp[2] - .45f * lp[1]);
      r += .26f * (lp[1] + lp[3] - .45f * lp[2]);
      output[0] = wet * (outChannels == 1 ? .5f * (l + r) : l);
      if (outChannels > 1) output[1] = wet * r;
    }
  }

 private:
  struct Butterworth {
    float b0{}, b1{}, a1{}, a2{}, z1{}, z2{};
    void Configure(float rate, float hz, bool high) {
      const float k = std::tan(3.14159265f * hz / rate);
      const float q = 1.41421356f * k;
      const float inv = 1.f / (1.f + q + k * k);
      b0 = (high ? 1.f : k * k) * inv;
      b1 = high ? -2.f * b0 : 2.f * b0;
      a1 = 2.f * (k * k - 1.f) * inv;
      a2 = (1.f - q + k * k) * inv;
    }
    float Step(float x) {
      const float y = b0 * x + z1;
      z1 = QuietZero(b1 * x - a1 * y + z2);
      z2 = QuietZero(b0 * x - a2 * y);
      return y;
    }
  } highPass, lowPass;

  float Tap(int i) const {
    const int pos = head - taps[i];
    return buffer[pos < 0 ? pos + taps[5] : pos];
  }
  void Sleep() {
    awake = false;
    wet = 0.f;
    head = quiet = 0;
    lp.fill(0.f);
    cursor = start;
    highPass.z1 = highPass.z2 = lowPass.z1 = lowPass.z2 = 0.f;
    std::fill_n(buffer.data(), used, 0.f);
  }

  // Packed early ring and four disjoint late lines (40,336 bytes at 48 kHz).
  std::vector<float> buffer;
  std::array<int, 6> taps{};
  std::array<int, 4> start{}, end{}, cursor{};
  std::array<float, 4> lp{};
  int head = 0, quiet = 0, tailFrames = 0, used = 0;
  float wet = 0.f, damping = 0.f, slew = 0.f;
  bool awake = false;
};

}  // namespace ApexEarth::VehicleAudio
