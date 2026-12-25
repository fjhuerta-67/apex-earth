#pragma once

#include "ApexSession.h"
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <thread>

namespace ApexEarth {
// One worker per active car, not one task per tick or wheel. Integration is
// sequential; the game and renderer proceed independently. No UObjects here.
class PhysicsRunner {
 public:
  using Clock = std::chrono::steady_clock;

  PhysicsRunner(const CarSpec& car, const TrackData& track) : session_(car, track) {
    Prime();
    worker_ = std::thread(&PhysicsRunner::Run, this);
  }
  PhysicsRunner(const PhysicsRunner&) = delete;
  PhysicsRunner& operator=(const PhysicsRunner&) = delete;
  ~PhysicsRunner() {
    {
      std::lock_guard lock(mutex_);
      stopping_ = true;
    }
    wake_.notify_one();
    worker_.join();
  }

  // Return a cohesive, sector-allocation-free render snapshot. Coalesce input
  // between bursts but don't lose a paddle press on a very fast display.
  TelemetryFrame Drive(DriverInput next, bool digital, double response) {
    std::lock_guard lock(mutex_);
    next.shiftUp |= input_.shiftUp;
    next.shiftDown |= input_.shiftDown;
    input_ = next;
    digital_ = digital;
    response_ = response;
    lastInput_ = Clock::now();
    if (!active_ && !session_.sim.finished) {
      lastStep_ = lastInput_;
      active_ = true;
      wake_.notify_one();
    }
    return session_.Frame(false);
  }

  TelemetryFrame Frame() const {
    std::lock_guard lock(mutex_);
    return session_.Frame(false);
  }
  void Pause() {
    std::lock_guard lock(mutex_);
    Suspend();
  }
  void SwitchCar(const CarSpec& car) {
    std::lock_guard lock(mutex_);
    Suspend();
    session_.sim.SetCarSpec(car, true);
    session_.Restart();
    Prime();
  }
  void Restart() {
    std::lock_guard lock(mutex_);
    Suspend();
    session_.Restart();
    Prime();
  }
  double Rewind() {
    std::lock_guard lock(mutex_);
    Suspend();
    return session_.Rewind();
  }
  void SetWetness(double wet) {
    std::lock_guard lock(mutex_);
    session_.sim.SetWetness(wet);
  }
  void SetAids(const GarageSetup& setup) {
    std::lock_guard lock(mutex_);
    session_.sim.setup = setup;  // Never refill fuel on an assist change.
  }

#ifdef APEX_RUNNER_TEST
  std::thread::id ThreadId() const { return worker_.get_id(); }
  bool WaitForTime(double target) {
    std::unique_lock lock(mutex_);
    return observed_.wait_for(lock, std::chrono::seconds(2), [&] {
      return session_.sim.simTimeS >= target || !active_;
    }) && session_.sim.simTimeS >= target;
  }
#endif

 private:
  void Prime() { session_.Advance(kFixedDt, {}, true, 1.); }
  void Suspend() {
    if (!active_) return;
    active_ = false;
    input_ = {};
    ++epoch_;
    wake_.notify_one();
#ifdef APEX_RUNNER_TEST
    observed_.notify_all();
#endif
  }
  void Run() {
    using namespace std::chrono;
    std::unique_lock lock(mutex_);
    for (;;) {
      wake_.wait(lock, [this] { return stopping_ || active_; });
      if (stopping_) return;
      const auto generation = epoch_;
      // A 4 ms wake-up target amortizes scheduler overhead. Elapsed time,
      // not a presumed display cadence, determines the number of 1 ms steps.
      if (wake_.wait_until(lock, lastStep_ + milliseconds(4), [&] {
            return stopping_ || !active_ || epoch_ != generation;
          })) continue;
      const auto now = Clock::now();
      if (now - lastInput_ > milliseconds(250)) {
        // Stop stale throttle during loading, minimization or a stalled game thread.
        Suspend();
      } else {
        const double elapsed = duration<double>(now - lastStep_).count();
        lastStep_ = now;
        session_.Advance(std::min(elapsed, .032), input_, digital_, response_);
        input_.shiftUp = input_.shiftDown = false;
        if (session_.sim.finished) Suspend();
      }
#ifdef APEX_RUNNER_TEST
      observed_.notify_one();
#endif
    }
  }

  DriveSession session_;
  mutable std::mutex mutex_;
  std::condition_variable wake_;
#ifdef APEX_RUNNER_TEST
  std::condition_variable observed_;
#endif
  std::thread worker_;
  Clock::time_point lastInput_{}, lastStep_{};
  DriverInput input_{};
  uint64_t epoch_ = 0;
  bool active_ = false, stopping_ = false, digital_ = false;
  double response_ = 1.;
};
}  // namespace ApexEarth
