#include "ApexSession.h"
#include <cassert>
#include <iostream>

int main() {
  using namespace ApexEarth;
  const auto track = CreateFlatTestTrack(5000);
  for (const auto &id : GetHeroCarIds()) {
    DriveSession a(GetCarPreset(id), track), b(GetCarPreset(id), track);
    DriverInput in{};
    in.throttle = .75;
    assert(a.Rewind() == 0);
    for (int i = 0; i < 180; ++i)
      a.Advance(1. / 60., in, true, 1);
    assert(a.GridSeconds() == 0 && a.Frame().speedKmh < .5);
    for (int i = 0; i < 900; ++i)
      a.Advance(1. / 60., in, true, 1);
    for (int i = 0; i < 144 * 18; ++i)
      b.Advance(1. / 144., in, true, 1);
    assert(a.Frame().speedKmh > 95 && a.Frame().pos.z == b.Frame().pos.z);
    assert(std::abs(a.Frame().simTimeS - 18) < 1.e-8);
    assert(a.Rewind() == 3.5);
    for (int i = 0; i < 350; ++i)
      a.Advance(.01, in, true, 1);
    assert(a.Frame().pos.z == b.Frame().pos.z);
    b.sim.SetWetness(1);
    for (int j = 0; j < 5; ++j)
      b.Rewind();
    assert(std::abs(b.Frame().simTimeS - 6) < .00001 && b.Frame().wetness == 1);
    a.Restart();
    assert(a.GridSeconds() == 3 && a.Rewind() == 0);
  }
  // Roll the ring more than twice and branch after a sector. A light HUD
  // frame must not copy splits, and seeking must preserve the recorded split.
  auto staged = CreateFlatTestTrack(9000);
  staged.sectorSplitsM = {20, 100, 9000};
  DriveSession race(MakePorsche959Spec(), staged);
  DriverInput gas{};
  gas.throttle = .65;
  for (int i=0; i<3600; ++i) race.Advance(.01, gas, false, 1);
  const auto results = race.Frame();
  assert(results.sectorTimesS.size()==2 && race.Frame(false).sectorTimesS.empty());
  assert(race.Rewind()==3.5 && race.Frame().sectorTimesS == results.sectorTimesS);
  for (int i=0; i<350; ++i) race.Advance(.01, gas, false, 1);
  assert(race.Frame().pos.z == results.pos.z);
  for (int i=0; i<4; ++i) race.Rewind();
  assert(std::abs(race.Frame().simTimeS-24)<.00001 && race.Rewind()==0);
  std::cout << "60 vs 144 FPS, countdown, fixed rewind ring, sector frames and restart passed\n";
}
