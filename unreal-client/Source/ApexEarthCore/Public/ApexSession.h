#pragma once
#include "ApexVehicleSim.h"
#include <vector>

namespace ApexEarth {
// Integrate in 1 ms steps regardless of render cadence. Cap catch-up after a
// shader compile or window drag. This is not a hard real-time scheduler.
class DriveSession {
 public:
  VehicleSim sim;
  explicit DriveSession(const CarSpec& car, const TrackData& track)
      : sim(car, track), history_(kCapacity) {
    Restart();
  }

  void Restart() {
    sim.ResetAtS(10.0);
    sim.simTimeS = 0;
    sim.SetLaunchHold(true);
    pending_ = 0;
    ticks_ = 0;
    next_ = used_ = 0;
    input_ = {};
    // Allocate once per track, not every 100 ms. All snapshots are assigned
    // in place, including their sector arrays. Never put this ring on the stack.
    for (auto& slot : history_)
      slot.snapshot.sectorTimesS.reserve(sim.trackQuery.track.sectorSplitsM.size());
  }
  double GridSeconds() const { return std::max(0, kLaunchTicks - ticks_) * kFixedDt; }
  void Advance(double seconds, DriverInput controls, bool digitalSteer, double response) {
    if (!std::isfinite(seconds) || seconds <= 0 || sim.finished) return;
    pending_ += std::min(seconds, 0.1);
    const int count = static_cast<int>((pending_ + 1e-10) / kFixedDt);
    if (!count) return;
    pending_ -= count * kFixedDt;
    const double oldSteer = input_.steer;
    input_ = controls;
    input_.steer = oldSteer;
    const double steer = Clamp(controls.steer, -1., 1.);
    const double rate = Clamp(response, 0.25, 2.) * (digitalSteer ? (steer == 0 ? 12 : 5) : 35);
    for (int i = 0; i < count && !sim.finished; ++i) {
      const double limit = digitalSteer && steer != 0
          ? Clamp(1. / (1. + 0.0028 * sim.velWorld.LengthSq()), 0.075, 1.) : 1.;
      input_.steer += (steer * limit - input_.steer) * rate * kFixedDt;
      sim.Step(input_);
      ++ticks_;
      if (ticks_ == kLaunchTicks) sim.SetLaunchHold(false);
      if (ticks_ >= kLaunchTicks && ticks_ % kSnapshotTicks == 0) {
        auto& slot = history_[next_];
        slot.tick = ticks_;
        slot.snapshot = static_cast<const VehicleStateSnapshot&>(sim);
        slot.controls = input_;
        next_ = (next_ + 1) % kCapacity;
        used_ = std::min(used_ + 1, kCapacity);
      }
    }
  }
  // Branch the timeline: the next capture overwrites discarded future samples.
  // Don't rewind the driver's current setup and weather choices.
  double Rewind() {
    if (!used_) return 0;
    const int before = ticks_;
    while (used_ > 1 && Last().tick > before - 3500) {
      next_ = (next_ + kCapacity - 1) % kCapacity;
      --used_;
    }
    const auto& last = Last();
    const double wet = sim.wetness;
    const auto setup = sim.setup;
    sim.RestoreSnapshot(last.snapshot);
    sim.setup = setup;
    sim.SetWetness(wet);
    input_ = last.controls;
    ticks_ = last.tick;
    pending_ = 0;
    return (before - ticks_) * kFixedDt;
  }
  TelemetryFrame Frame(bool includeSectors = true) const {
    return sim.GetTelemetryFrame(input_, includeSectors);
  }

 private:
  static constexpr int kLaunchTicks = 3000;
  static constexpr int kSnapshotTicks = 100;
  static constexpr size_t kCapacity = 12000 / kSnapshotTicks + 1;
  struct Moment {
    int tick = 0;
    VehicleStateSnapshot snapshot;
    DriverInput controls;
  };
  const Moment& Last() const { return history_[(next_ + kCapacity - 1) % kCapacity]; }
  std::vector<Moment> history_;
  size_t next_ = 0, used_ = 0;
  int ticks_ = 0;
  double pending_ = 0;
  DriverInput input_{};
};
} // namespace ApexEarth
