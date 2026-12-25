#include "../Source/ApexEarth/Private/ApexAudioModel.h"
#include "../Source/ApexEarth/Private/ApexTunnel.h"
#include "ApexPresets.h"

#include <cassert>
#include <cmath>
#include <iostream>
#include <limits>
#include <memory>
#include <numeric>
#include <vector>

using namespace ApexEarth;
using namespace ApexEarth::VehicleAudio;
using Buffer = std::vector<std::int16_t>;

static double Amplitude(const Buffer& pcm, double hz) {
  double x = 0., y = 0.;
  for (int i = 0; i < sampleRate; ++i) {
    const double angle = 2. * kPi * hz * i / sampleRate;
    x += pcm[i] * std::cos(angle);
    y += pcm[i] * std::sin(angle);
  }
  return 2. * std::hypot(x, y) / (sampleRate * 32767.);
}

static double Energy(const Buffer& pcm) {
  return std::inner_product(pcm.begin(), pcm.end(), pcm.begin(), 0.);
}

static Mix Read(Mixer& mixer, const TelemetryFrame& f, const CarSpec& car) {
  return mixer.Update(f, car, 1.f, 1.f, 1.f, false);
}

static void TestTunnel() {
  auto tank = std::make_unique<TunnelReturn>();
  for (const int rate : {16000, 44100, 48000, 96000, 192000}) {
    tank->Init(static_cast<float>(rate));
    const int count = rate * 3;
    std::vector<float> input(count, 0.f), stereo(2 * count, -1.f), chunked(2 * count);
    input.front() = 1.f;
    tank->Render(input.data(), 1, stereo.data(), 2, count, .75f);
    assert(tank->Sleeping());
    // Wet-only: not a single dry sample, and different path lengths per ear.
    const int left = static_cast<int>(std::lround(rate * .0105));
    const int right = static_cast<int>(std::lround(rate * .014));
    for (int i = 0; i < right; ++i) {
      if (i < left) assert(stereo[i * 2] == 0.f);
      assert(stereo[i * 2 + 1] == 0.f);
    }
    assert(stereo[left * 2] > 0.f && stereo[right * 2 + 1] > 0.f);
    double early = 0., late = 0., end = 0.;
    for (int i = 0; i < count * 2; ++i) {
      const float v = stereo[i];
      assert(std::isfinite(v) && std::abs(v) < 1.f);
      if (i < rate) early += v * v;
      else if (i < 2 * rate) late += v * v;
      else end += v * v;
      if (i > 5.5 * rate) assert(v == 0.f);
    }
    assert(early > late && late > end && end > 0.);
    // Matching output regardless of device block boundaries, including the
    // ring wrap, reflection tails and sleep transition.
    for (int i = 0; i < count; i += 421) {
      tank->Render(input.data() + i, 1, chunked.data() + 2 * i, 2, std::min(421, count - i), .75f);
    }
    assert(stereo == chunked);
  }
  tank->Init(48000.f);
  std::vector<float> surround(4096 * 6), wet(4096 * 6, 1.f);
  surround[3] = 1.f;
  tank->Render(surround.data(), 6, wet.data(), 6, 4096, 1.f);
  assert(tank->Sleeping());  // No LFE input to the room.
  assert(std::all_of(wet.begin(), wet.end(), [](float v) { return v == 0.f; }));
  surround[4] = 1.f;
  tank->Render(surround.data(), 6, wet.data(), 6, 4096, .75f);
  assert(wet[504 * 6] > 0.f && !tank->Sleeping());
  for (int i = 0; i < 4096; ++i) for (int c = 2; c < 6; ++c) assert(wet[i * 6 + c] == 0.f);
  // A running tail fades to zero, then bypass does not leak into a new drive.
  tank->Render(surround.data(), 6, wet.data(), 6, 4096, 0.f);
  assert(tank->Sleeping());
  for (int i = 600 * 6; i < 4096 * 6; ++i) assert(wet[i] == 0.f);
  std::fill(surround.begin(), surround.end(), 0.f);
  surround[0] = std::numeric_limits<float>::quiet_NaN();
  tank->Render(surround.data(), 6, wet.data(), 6, 4096, 1.f);
  assert(std::all_of(wet.begin(), wet.end(), [](float v) { return v == 0.f; }));
  // After the short slew, the slider is linear. A closed return must never
  // process an input impulse into a future (re-opened) room.
  std::vector<float> mono(4096, 0.f), unity(4096), half(4096);
  mono[0] = 1.f;
  tank->Render(mono.data(), 1, half.data(), 1, 4096, 0.f);
  assert(tank->Sleeping() && std::all_of(half.begin(), half.end(), [](float v) { return v == 0.f; }));
  tank->Render(mono.data(), 1, unity.data(), 1, 4096, 1.f);
  tank->Init(48000.f);
  tank->Render(mono.data(), 1, half.data(), 1, 4096, .5f);
  for (int i = 600; i < 4096; ++i) assert(2.f * half[i] == unity[i]);
  std::cout << "Wet-only FDN: impulse timing, stereo, decay, block invariance, LFE, mute and sleep passed\n";
}

int main() {
#if defined(_M_X64) || defined(__x86_64__)
  const unsigned int before = _mm_getcsr();
  {
    ScopedDsp scope;
    assert((_mm_getcsr() & ScopedDsp::flush) == ScopedDsp::flush);
  }
  assert(_mm_getcsr() == before);
#endif
  TestTunnel();
  const auto mini = MakeMiniR58JcwSpec();
  const auto bmw = MakeBmw2002TurboSpec();
  const auto porsche = MakePorsche959Spec();
  const auto sentra = MakeSentraSer1993Spec();
  TelemetryFrame frame;
  frame.rpm = 3000;
  frame.throttle = 1;
  frame.speedMs = 28;
  for (const auto* car : {&mini, &porsche, &bmw, &sentra}) {
    Mixer mixer;
    const auto mix = Read(mixer, frame, *car);
    const bool six = car == &porsche;
    const double expectedHz = six ? 150. : 100.;
    const Profile profile = Describe(*car);
    assert(profile.rearEngine == six);
    assert(profile.turbo == (car != &sentra));
    assert((mix[Source::Turbo].tone.level > 0.f) == profile.turbo);
    for (Source kind : {Source::Engine, Source::Exhaust}) {
      const Tone t = mix[kind].tone;
      Generator continuous(kind, profile), chunked(kind, profile);
      Buffer full(sampleRate), blocks(sampleRate);
      continuous.Render(full.data(), sampleRate, t);
      for (int offset = 0; offset < sampleRate; offset += 701) {
        chunked.Render(blocks.data() + offset, std::min(701, sampleRate - offset), t);
      }
      assert(full == blocks);
      assert(Amplitude(full, expectedHz) > .15);
      assert(Amplitude(full, expectedHz + 5.) < .01);
      assert(Amplitude(full, expectedHz * 2.) > .10);
    }
    std::cout << car->id << ": engine + exhaust at " << expectedHz << " Hz, turbo=" << profile.turbo << '\n';
  }

  // At 3k RPM half of each load state comes from each neighboring anchor.
  const Stems partial(3000.f, .75f);
  std::array<bool, stemCount> recorded{};
  recorded[1] = true;
  assert(partial.weight[1] == .375f && partial.weight[2] == .375f);
  assert(partial.Missing(recorded) == .625f);
  recorded.fill(true);
  for (int rpm = 800; rpm < 8000; rpm += 37) {
    Stems bands(static_cast<float>(rpm), .37f);
    assert(bands.Missing(recorded) == 0.f);
    assert(std::abs(std::accumulate(bands.weight.begin(), bands.weight.end(), 0.) - 1.) < .00001);
  }

  Mixer mixer;
  const auto load = Read(mixer, frame, mini);
  frame.simTimeS += .02;
  frame.throttle = 0;
  const auto coast = Read(mixer, frame, mini);
  assert(coast[Source::Engine].tone.level < load[Source::Engine].tone.level);
  assert(coast[Source::Turbo].tone.detail > 0.f);  // Lift-off pressure release.
  assert(coast[Source::Rain].tone.level == 0.f && coast[Source::Wind].tone.level > 0.f);
  assert(coast[Tire(0)].tone.level == 0.f);
  frame.wetness = .85;
  frame.wheels[0].inContact = true;
  frame.wheels[0].loadN = 3500;
  frame.wheels[0].slipAngleDeg = 15.;
  const auto wet = Read(mixer, frame, mini);
  assert(wet[Tire(0)].tone.detail > 0.f && wet[Tire(1)].tone.detail == 0.f);
  assert(wet[Source::Rain].tone.level > .8f);
  frame.wheels[0].surfaceType = SurfaceType::Gravel;
  assert(Read(mixer, frame, mini)[Tire(0)].tone.level > wet[Tire(0)].tone.level);
  frame.segmentFlags = SegmentFlags::Tunnel;
  frame.simTimeS += .2;
  const auto tunnel = Read(mixer, frame, mini);
  assert(tunnel[Source::Rain].tone.level < wet[Source::Rain].tone.level);
  assert(tunnel.tunnel > 0.f && tunnel.tunnel < 1.f);
  assert(tunnel[Source::Exhaust].gain == wet[Source::Exhaust].gain);  // No dry boost or double return.
  assert(!Audible(Source::Impact, tunnel[Source::Impact].tone));
  assert(!Audible(Source::Rain, {}));
  assert(Audible(Tire(0), {600.f, 0.f, .3f}));  // Skid only when rolling beds are recorded.
  assert(!Audible(Source::Engine, {150.f, 0.f, 1.f}));  // Fully recorded region.
  const auto cabin = mixer.Update(frame, mini, 1.f, 1.f, 1.f, true);
  assert(cabin[Source::Exhaust].cutoffHz < tunnel[Source::Exhaust].cutoffHz);
  const auto muted = mixer.Update(frame, mini, 1.f, 1.f, 0.f, false);
  for (const auto& c : muted.channels) assert(c.gain == 0.f);
  assert(muted.tunnel == 0.f);
  const auto roadsOnly = mixer.Update(frame, mini, 0.f, 1.f, 1.f, false);
  assert(roadsOnly[Source::Exhaust].gain == 0.f && roadsOnly[Source::Rain].gain > 0.f);

  frame.simTimeS += .016;
  frame.velWorld.x = 12.;
  const auto strike = Read(mixer, frame, mini);
  assert(strike.impact == 1.f);
  frame.simTimeS += .016;
  frame.velWorld.x = 0.;
  assert(Read(mixer, frame, mini).impact == 0.f);  // Debounced.
  frame.simTimeS = .001;
  frame.velWorld.x = 70.;
  assert(Read(mixer, frame, mini).impact == 0.f);  // Rewind.
  Generator impact(Source::Impact, Describe(mini));
  Buffer block(4096);
  impact.Render(block.data(), 4096, strike[Source::Impact].tone);
  assert(Energy(block) == 0.);
  impact.Render(block.data(), 4096, strike[Source::Impact].tone, strike.impact);
  const double initial = Energy(block);
  assert(initial > 0.);
  for (int i = 0; i < 20; ++i) impact.Render(block.data(), 4096, strike[Source::Impact].tone);
  assert(Energy(block) < .00001 * initial);
  assert(Energy(block) == 0.);
  std::cout << "PCM continuity, stem weighting, slip, weather, cabin, mute and impacts passed\n";
}
