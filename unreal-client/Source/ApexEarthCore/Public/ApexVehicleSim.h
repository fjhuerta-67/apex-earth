#pragma once

#include <array>

#include "ApexPresets.h"
#include "ApexTrackQuery.h"
#include "ApexTypes.h"

namespace ApexEarth {

struct BrakeEvalResult {
  double torqueNm = 0.0;
  double fadeFactor = 0.0;
};

struct PowertrainOutput {
  std::array<double, 4> wheelDriveTorqueNm{0.0, 0.0, 0.0, 0.0};
  double rpm = 1050.0;
  int gear = 1;
  bool revLimiterActive = false;
  double effectiveThrottle = 0.0;
};

// A native C++20 6-DOF simulation. Sharing the snapshot's state layout avoids a
// second, manually synchronized list of fields for capture and restore.
class APEXEARTHCORE_API VehicleSim : public VehicleStateSnapshot {
 public:
  CarSpec spec;
  TrackQuery trackQuery;

  VehicleSim(const CarSpec& inSpec, const TrackData& inTrack);
  VehicleSim(const CarSpec& inSpec, const TrackData& inTrack, const GarageSetup& inSetup);

  void SetTrack(const TrackData& inTrack, double startS = 10.0);
  void SetCarSpec(const CarSpec& inSpec, bool keepPosition = false);
  void ApplySetup(const GarageSetup& inSetup);
  void SetWetness(double w);
  void SetLaunchHold(bool active);
  void ApplyExternalImpulse(double dvx, double dvy, double dvz, double dYawBody = 0.0);

  void ResetAtS(double s = 10.0, double initialSpeedMs = 0.0, double tireTempC = 78.0);
  // Snapshots are valid for the same track and car specification only.
  VehicleStateSnapshot CaptureSnapshot() const;
  void RestoreSnapshot(const VehicleStateSnapshot& snap);

  /** Single deterministic 1000 Hz tick (dt = 0.001 s). */
  void Step(const DriverInput& input, double dt = kFixedDt);
  TelemetryFrame GetTelemetryFrame(const DriverInput& input, bool includeSectors = true) const;

 private:
  void ResetPose(double s, double initialSpeedMs, double tireTempC, bool preserveTiming);
  void RightVehicleInPlace();
  std::array<bool, 4> drivenMask_{false, false, true, true};
};

}  // namespace ApexEarth
