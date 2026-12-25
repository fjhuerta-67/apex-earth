#pragma once

// No Unreal dependencies. The game thread maps telemetry to a mix. Each audio
// voice owns an independent signal generator and never reads the simulation.
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>

#include "ApexAudioDsp.h"
#include "ApexTypes.h"

namespace ApexEarth::VehicleAudio {

constexpr int sampleRate = 48000;
constexpr std::array<float, 4> references{1000.f, 2000.f, 4000.f, 6000.f};
constexpr int bandCount = static_cast<int>(references.size());
constexpr int stemCount = bandCount * 2;  // Load, then coast.

enum class Source { Engine, Exhaust, Turbo, FrontLeft, FrontRight, RearLeft, RearRight, Wind, Rain, Impact, Count };
constexpr int sourceCount = static_cast<int>(Source::Count);
constexpr int Index(Source s) { return static_cast<int>(s); }
constexpr Source Tire(int wheel) { return static_cast<Source>(Index(Source::FrontLeft) + wheel); }
constexpr bool IsMotor(Source s) { return s == Source::Engine || s == Source::Exhaust; }

inline float Unit(double x) {
  return std::isfinite(x) ? static_cast<float>(std::clamp(x, 0.0, 1.0)) : 0.f;
}

struct Profile {
  int cylinders;
  bool rearEngine;
  bool turbo;
  float brightness;
  float spoolSeconds;
};

inline Profile Describe(const CarSpec& spec) {
  const auto& base = spec.visualId.empty() ? spec.id : spec.visualId;
  const bool boosted = spec.aspiration == AspirationType::TURBO && spec.id != "sentra_ser_1993";
  const bool rear = spec.audioRearEngine < 0 ? base == "porsche_959" : spec.audioRearEngine != 0;
  const int cylinders = spec.audioCylinders > 0 ? spec.audioCylinders : (base == "porsche_959" ? 6 : 4);
  if (base == "porsche_959") return {cylinders, rear, boosted, .78f, .24f};
  if (base == "mini_r58_jcw") return {cylinders, rear, boosted, .93f, .13f};
  if (base == "bmw_2002_turbo") return {cylinders, rear, boosted, .58f, .46f};
  return {cylinders, rear, boosted, 1.15f, .16f};
}

// Linear, unity-sum crossfades. A partial recording set only replaces the
// corresponding RPM/load region, not all other sounds for this car.
struct Stems {
  std::array<float, stemCount> weight{};

  Stems(float rpm, float load) {
    int low = 0;
    while (low + 2 < bandCount && rpm > references[low + 1]) ++low;
    const float blend = Unit((rpm - references[low]) / (references[low + 1] - references[low]));
    weight[low] = (1 - blend) * load;
    weight[low + 1] = blend * load;
    weight[bandCount + low] = (1 - blend) * (1 - load);
    weight[bandCount + low + 1] = blend * (1 - load);
  }

  float Missing(const std::array<bool, stemCount>& available) const {
    float total = 0.f;
    for (int i = 0; i < stemCount; ++i) if (!available[i]) total += weight[i];
    return total;
  }
};

struct Tone {
  float hz = 0.f;
  float level = 0.f;    // Relative amplitude, pre-bus.
  float detail = 0.f;   // Load, pressure release, or tire scrub.
  float texture = 0.f;  // Road grain, or wind speed.
};

inline bool Audible(Source kind, const Tone& tone) {
  if (kind == Source::Impact) return false;  // Impulse, not a continuous voice.
  if (tone.level > .00001f) return true;
  const bool hasSeparateNoise = kind == Source::Turbo || (kind >= Tire(0) && kind <= Tire(3));
  return hasSeparateNoise && tone.detail > .00001f;
}

struct Channel {
  Tone tone;
  float gain = 0.f;
  float cutoffHz = 20000.f;
};

struct Mix {
  std::array<Channel, sourceCount> channels{};
  float rpm = 0.f;
  float load = 0.f;
  float impact = 0.f;
  float tunnel = 0.f;  // Normalized environment envelope, before the user's return control.
  const Channel& operator[](Source s) const { return channels[Index(s)]; }
};

class Mixer {
 public:
  Mix Update(const TelemetryFrame& f, const CarSpec& spec, float engineGain, float roadGain,
             float masterGain, bool cockpit) {
    const Profile profile = Describe(spec);
    const double dt = f.simTimeS - lastTime;
    const bool reset = lastTime < 0 || dt < 0 || dt > .25;
    lastTime = f.simTimeS;
    const float engine = Unit(masterGain) * Unit(engineGain);
    const float road = Unit(masterGain) * Unit(roadGain);
    const float speed = Unit(f.speedMs / 75.0);
    const float wet = Unit(f.wetness);
    const bool inside = (f.segmentFlags & SegmentFlags::Tunnel) != 0;
    if (reset) tunnelPhase = inside ? 1.f : 0.f;
    else tunnelPhase = Unit(tunnelPhase + dt / (inside ? .45 : -.60));
    const float tunnel = tunnelPhase * tunnelPhase * (3.f - 2.f * tunnelPhase);

    Mix mix;
    mix.tunnel = (engine > 0.f || road > 0.f) ? tunnel : 0.f;
    auto channel = [&](Source s, float gain, float cutoff, Tone tone) {
      mix.channels[Index(s)] = {tone, gain, cockpit ? cutoff : 20000.f};
    };
    mix.rpm = std::isfinite(f.rpm) ? static_cast<float>(Clamp(f.rpm, 0.0, 22000.0)) : 0.f;
    const float rev = Unit(mix.rpm / std::max(spec.redlineRpm, 1.0));
    mix.load = f.revLimiterActive ? 0.f : Unit(f.throttle) * (f.tcActive ? .55f : 1.f);
    // A four-stroke fires each cylinder once every two crankshaft revolutions.
    const float fireHz = mix.rpm * static_cast<float>(profile.cylinders) / 120.f;
    const float power = Unit(mix.rpm / 450.f) * (.38f + .32f * rev + .3f * mix.load)
                      * (f.revLimiterActive ? .46f : 1.f);
    channel(Source::Engine, engine * (cockpit ? .29f : .23f), 4200.f, {fireHz, power, mix.load});
    channel(Source::Exhaust, engine * (cockpit ? .15f : .32f), 2150.f, {fireHz, power, mix.load});
    if (profile.turbo) {
      const float request = Unit((rev - .23f) * 1.6f) * mix.load;
      const float seconds = request > boost ? profile.spoolSeconds : .17f;
      boost = QuietZero(boost + (request - boost) * (reset ? 1.f : Unit(1 - std::exp(-dt / seconds))));
      channel(Source::Turbo, engine * .085f, 5300.f, {880.f + 2150.f * boost, boost, Unit(boost - request)});
    }

    for (int i = 0; i < 4; ++i) {
      const auto& wheel = f.wheels[i];
      const double radius = i < 2 ? spec.frontWheelRadiusM : spec.rearWheelRadiusM;
      const double roll = std::abs(wheel.angularVelRadS) * radius;
      const float motion = Unit(std::max(f.speedMs, roll) / 5.0);
      const float contact = wheel.inContact ? Unit(wheel.loadN / 2200.0) * motion : 0.f;
      const float slip = Unit(std::max(std::abs(wheel.slipAngleDeg) / 10.0,
                                      std::abs(wheel.slipRatio) / .22) - .23);
      float grain = .12f;
      switch (wheel.surfaceType) {
        case SurfaceType::AsphaltSmooth: break;
        case SurfaceType::AsphaltRough: grain = .36f; break;
        case SurfaceType::RumbleStrip: grain = 1.f; break;
        case SurfaceType::Shoulder: grain = .53f; break;
        case SurfaceType::Gravel: grain = .84f; break;
        case SurfaceType::Grass: grain = .65f; break;
      }
      const float rolling = contact * (.16f + .43f * speed + .29f * grain + .12f * wet);
      const float squeal = contact * slip * (1.f - .52f * wet) * (1.f - .60f * grain);
      channel(Tire(i), road * (cockpit ? .096f : .135f), 3200.f,
              {535.f + 35.f * static_cast<float>(i) + 340.f * speed + 170.f * slip, rolling, squeal, grain});
    }
    channel(Source::Wind, road * (cockpit ? .12f : .26f), 2600.f,
            {0.f, speed * std::sqrt(speed) * (1.f - .36f * tunnel), 0.f, speed});
    // Wetness is the available proxy for precipitation. Wet tires persist under cover.
    channel(Source::Rain, road * .118f, 5200.f, {0.f, wet * (1.f - tunnel)});
    channel(Source::Impact, road * .52f, 6400.f, {82.f, 1.f});

    // Telemetry has no collision event: detect abrupt velocity changes and heavy
    // landings, never the initial spawn, a paused frame, or a rewind discontinuity.
    if (reset) nextImpactTime = f.simTimeS;
    if (!reset && dt > .0005 && f.simTimeS >= nextImpactTime) {
      const double g = (f.velWorld - previousVelocity).Length() / (dt * kGravity);
      const double shock = std::max(g, std::abs(f.vertG - 1.0));
      if (shock > 3.0) {
        mix.impact = Unit(.22 + (shock - 3.) * .11);
        nextImpactTime = f.simTimeS + .18;
      }
    }
    previousVelocity = f.velWorld;
    return mix;
  }

 private:
  double lastTime = -1, nextImpactTime = 0;
  Vec3 previousVelocity{};
  float boost = 0.f, tunnelPhase = 0.f;
};

// Fixed-rate, mono signed PCM16. State survives buffer boundaries; no heap
// allocations, UObject access, or game-thread locks inside the generator.
class Generator {
 public:
  Generator(Source source, Profile profile)
      : kind(source), character(profile), seed(0x25743u * (1u + Index(source))) {}

  void Render(std::int16_t* out, int count, const Tone& target, float hit = 0.f) {
    if (count <= 0) return;
    const bool quiet = kind == Source::Impact ? hit <= 0.f && envelope < .00001f
                                               : !Audible(kind, target) && !Audible(kind, current);
    if (quiet) {
      std::fill_n(out, count, std::int16_t{});
      started = false;
      return;
    }
    [[maybe_unused]] ScopedDsp scope;
    if (!started) {
      current = {};
      current.hz = target.hz;
      started = true;
    }
    if (hit > 0.f) {
      envelope = hit;
      phase = 0.f;
    }
    for (int i = 0; i < count; ++i) {
      // About 7 ms of smoothing at 48 kHz, independent of video frame rate.
      current.hz += .003f * (target.hz - current.hz);
      current.level += .003f * (target.level - current.level);
      current.detail += .003f * (target.detail - current.detail);
      current.texture += .003f * (target.texture - current.texture);
      float value = Sample();
      // Unit slope at the knee; prevent hard clipping before UE's mixer.
      const float excess = std::abs(value) - .75f;
      if (excess > 0.f) value = std::copysign(.75f + .25f * excess / (.25f + excess), value);
      out[i] = static_cast<std::int16_t>(value * 32767.f);
    }
  }

 private:
  float Sample() {
    seed = 1664525u * seed + 1013904223u;
    const float noise = static_cast<float>(seed >> 8) / 8388608.f - 1.f;
    low += .033f * (noise - low);
    mid += .31f * (noise - mid);
    const float hiss = mid - low;
    const float amount = current.level;
    const float detail = current.detail;
    const float grain = current.texture;
    constexpr float tau = static_cast<float>(2 * kPi);
    phase += current.hz / sampleRate;
    if (phase >= 1.f) phase -= 1.f;

    switch (kind) {
      case Source::Engine:
      case Source::Exhaust: {
        // Shared firing order; offset the pipe and emphasize its lower harmonics.
        const bool pipe = kind == Source::Exhaust;
        const float angle = tau * phase - (pipe ? .72f : 0.f);
        const float h1 = std::sin(angle);
        const float twiceCos = 2.f * std::cos(angle);
        const float h2 = twiceCos * h1;
        const float h3 = twiceCos * h2 - h1;
        const float h4 = twiceCos * h3 - h2;
        const float edge = character.brightness * (.42f + .58f * detail);
        const float body = pipe ? .52f * h1 + .20f * h2 : .31f * h1 + .24f * h2;
        const float high = pipe ? .085f * h3 : .19f * h3 + .13f * h4;
        // Shape narrow combustion pulses with a fixed body resonance, so the
        // engine changes timbre rather than just transposing a harmonic stack.
        float pulse = .5f + .5f * h1;
        pulse *= pulse;
        pulse *= pulse;
        pulse *= pulse;
        const float pressure = pulse * (1.f + .58f * hiss) - .19638f;  // Remove mean sin^16.
        const float band = resonance * previous - .984064f * older + .008f * (pressure - pastPressure);
        older = previous;
        previous = band;
        pastPressure = lastPressure;
        lastPressure = pressure;
        const float intake = hiss * (.06f + .19f * detail) * (.2f + pulse);
        return amount * (body + edge * (high + .36f * band + .13f * pressure + intake));
      }
      case Source::Turbo:
        return amount * (.25f * std::sin(tau * phase) + .45f * hiss) + detail * .74f * hiss;
      case Source::Wind:
        return amount * (1.95f * low + grain * .34f * hiss);
      case Source::Rain:
        if (noise > .996f) drop = .72f;
        drop = QuietZero(drop * .988f);
        return amount * (.20f + drop) * (noise - mid);
      case Source::Impact: {
        const float strike = .69f * std::sin(tau * phase) + envelope * .53f * (noise - mid);
        envelope = QuietZero(envelope * .99974f);
        return envelope * strike;
      }
      default: {
        // Distinct granular tick on loose surfaces and a regular strip thrum.
        if (noise > .997f && grain > .55f && grain < .90f) drop = .6f;
        drop = QuietZero(drop * .984f);
        rumblePhase += current.hz * .17f / sampleRate;
        if (rumblePhase >= 1.f) rumblePhase -= 1.f;
        const float thrum = grain > .9f ? .32f * Unit((grain - .9f) * 10.f) * std::sin(tau * rumblePhase) : 0.f;
        const float road = amount * (1.3f * low + (.25f + .42f * grain + drop) * hiss + thrum);
        const float skid = detail > .00001f ? detail * (.42f * std::sin(tau * phase + 2.f * low) + .52f * hiss) : 0.f;
        return road + skid;
      }
    }
  }

  Source kind;
  Profile character;
  std::uint32_t seed;
  Tone current{};
  bool started = false;
  float phase = 0.f, low = 0.f, mid = 0.f, envelope = 0.f, drop = 0.f, rumblePhase = 0.f;
  // Band-pass poles of radius 0.992 for the engine bay / exhaust cavity.
  float resonance = 1.984f * std::cos(static_cast<float>(2 * kPi) * character.brightness *
                                    (kind == Source::Exhaust ? 315.f : 1060.f) / sampleRate);
  float previous = 0.f, older = 0.f, pastPressure = 0.f, lastPressure = 0.f;
};

}  // namespace ApexEarth::VehicleAudio
