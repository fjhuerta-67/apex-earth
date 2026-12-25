#define APEX_RUNNER_TEST
#include "ApexPhysicsRunner.h"
#include <cassert>
#include <cmath>
#include <iostream>

int main() {
  using namespace ApexEarth;
  auto track = CreateFlatTestTrack();
  PhysicsRunner runner(MakeMiniR58JcwSpec(), track);
  assert(runner.ThreadId() != std::this_thread::get_id());
  const auto start = runner.Frame();
  DriverInput gas{};
  gas.throttle = .9;
  runner.Drive(gas, true, 1.);
  // The caller is blocked here: frames can advance only on the worker.
  assert(runner.WaitForTime(start.simTimeS + .08));
  runner.Pause();
  const double t = runner.Frame().simTimeS;
  assert(!runner.WaitForTime(t + .001));
  assert(runner.Frame().speedKmh == 0 && runner.Frame().rpm > start.rpm);
  // Race a render reader against pause, live setup and model switches.
  std::thread reader([&] {
    for (int i = 0; i < 2000; ++i) {
      const auto f = runner.Frame();
      assert(std::isfinite(f.rpm) && f.sectorTimesS.empty() && f.gear >= -1);
    }
  });
  for (auto id : GetHeroCarIds()) {
    const auto spec = GetCarPreset(id);
    runner.SwitchCar(spec);
    runner.SetWetness(.95);
    runner.SetAids(spec.defaultSetup);
    assert(runner.Frame().wetness == .95 && runner.Frame().simTimeS == kFixedDt);
    runner.Drive(gas, false, 1.);
    assert(runner.WaitForTime(.025));
    runner.Restart();
    assert(runner.Rewind() == 0);
  }
  reader.join();
  runner.Drive(gas, true, 1.);
  assert(!runner.WaitForTime(1.));  // No input heartbeat: stale throttle must time out.
  double stalled = runner.Frame().simTimeS;
  assert(stalled <= .255);
  runner.Drive(gas, true, 1.);
  assert(runner.WaitForTime(stalled + .02));
  runner.SwitchCar(MakePorsche959Spec());
  // Feed a steady control during an actual timed run; compare the rewind to
  // serial integration at exactly the captured tick rather than wall time.
  for (int heartbeat=1; heartbeat<=45; ++heartbeat) {
    runner.Drive(gas, true, 1.);
    assert(runner.WaitForTime(heartbeat*.1));
  }
  runner.Pause();
  const double before=runner.Frame().simTimeS;
  const double jump=runner.Rewind();
  const auto rewound=runner.Frame();
  assert(jump>1.4 && std::abs(before-jump-rewound.simTimeS)<.000001);
  DriveSession reference(MakePorsche959Spec(),track);
  reference.sim.SetWetness(.95);
  reference.Advance(kFixedDt, {}, true, 1.);
  for(int i=1; i<std::lround(rewound.simTimeS*1000.); ++i) reference.Advance(kFixedDt,gas,true,1.);
  assert(rewound.pos.z==reference.Frame().pos.z && rewound.rpm==reference.Frame().rpm);
  std::cout << "Dedicated physics thread, watchdog, stop, resume, car changes, timed rewind and replay passed\n";
}
