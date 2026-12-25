#pragma once

#include "Templates/UniquePtr.h"

class AActor;
namespace ApexEarth {
struct CarSpec;
struct TelemetryFrame;
}

// Game thread only. Initialize after the pawn root exists, update once per
// rendered frame (not per physics substep), and Stop from EndPlay.
class FApexSound {
 public:
  FApexSound();
  ~FApexSound();
  FApexSound(const FApexSound&) = delete;
  FApexSound& operator=(const FApexSound&) = delete;

  void Initialize(AActor* Owner);
  void SetSpatialPlugin(bool bUsePlugin);
  void SetTunnelMix(float Mix);  // Wet return only, 0..1; zero is dry bypass.
  void Update(const ApexEarth::TelemetryFrame& Frame, const ApexEarth::CarSpec& Spec,
              float EngineGain, float RoadGain, float MasterGain, bool bCockpit);
  void Stop();

 private:
  struct FImpl;
  TUniquePtr<FImpl> Impl;
  float TunnelMix = .75f;
};
