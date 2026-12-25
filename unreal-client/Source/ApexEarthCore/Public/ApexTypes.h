#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

#include "ApexMath.h"

namespace ApexEarth {

constexpr double kFixedDt = 0.001;  // 1000 Hz deterministic physics step
constexpr double kGravity = 9.80665;
constexpr double kSeaLevelAirDensity = 1.225;
constexpr int kSplineStride = 19;
constexpr uint32_t kFlagLanesShift = 8;

enum class SurfaceType : int32_t {
  AsphaltSmooth = 0,
  AsphaltRough = 1,
  RumbleStrip = 2,
  Shoulder = 3,
  Gravel = 4,
  Grass = 5,
};

namespace SegmentFlags {
constexpr uint32_t None = 0;
constexpr uint32_t Bridge = 1u << 0;
constexpr uint32_t Tunnel = 1u << 1;
constexpr uint32_t Roundabout = 1u << 2;
constexpr uint32_t GuardrailLeft = 1u << 3;
constexpr uint32_t GuardrailRight = 1u << 4;
constexpr uint32_t OneWay = 1u << 5;
}  // namespace SegmentFlags

inline int DecodeLaneCount(uint32_t flags) {
  const int n = static_cast<int>((flags >> kFlagLanesShift) & 0xFu);
  return (n >= 1 && n <= 8) ? n : 2;
}

inline bool IsOneWaySegment(uint32_t flags) {
  return (flags & SegmentFlags::OneWay) != 0u;
}

enum class DrivetrainLayout { RWD, AWD, FWD };
enum class AspirationType { NA, TURBO };
enum class AudioEngineProfile { Flat6, V8Race, TurboI4, JdmTurbo6, F1V10, NaturalI4 };

struct TrackData {
  std::string id;
  std::string name;
  double originLat = 0.0;
  double originLon = 0.0;
  double lengthM = 0.0;
  double sampleSpacingM = 2.0;
  int sampleCount = 0;
  double baseAltitudeM = 0.0;
  double minAltitudeM = 0.0;
  double maxAltitudeM = 0.0;
  bool driveOnRight = true;
  bool isClosedLoop = false;
  std::vector<float> samples;  // length == sampleCount * kSplineStride
  std::vector<double> sectorSplitsM;
  int roughnessSeed = 0;
};

struct SampledSplinePoint {
  double s = 0, x = 0, y = 0, z = 0;
  double tx = 0, ty = 0, tz = -1;
  double rx = 1, ry = 0, rz = 0;
  double ux = 0, uy = 1, uz = 0;
  double curvature = 0;
  double grade = 0;
  double bankingRad = 0;
  double halfWidthM = 4.5;
  SurfaceType surfaceType = SurfaceType::AsphaltSmooth;
  uint32_t flags = 0;
};

struct TrackContactResult {
  bool valid = false;
  double s = 0.0;
  double lateralOffsetM = 0.0;
  double groundY = 0.0;
  Vec3 normal{0, 1, 0};
  SurfaceType surfaceType = SurfaceType::AsphaltSmooth;
  double gripMultiplier = 1.0;
  double rollingResistance = 0.013;
  double roughnessOffsetM = 0.0;
  double barrierPenetrationM = 0.0;
  double barrierNormalX = 0.0;
  double barrierNormalZ = 0.0;
  uint32_t flags = 0;
};

struct PacejkaParams {
  double muPeakLong = 1.32;
  double muPeakLat = 1.35;
  double Bx = 12.2, Cx = 1.42, Ex = -0.20;
  double By = 11.4, Cy = 1.26, Ey = -0.35;
  double fzNominal = 3600.0;
  double loadSensitivity = 0.06;
  double relaxationLengthLong = 0.14;
  double relaxationLengthLat = 0.18;
  double camberStiffness = 0.045;
  double pneumaticTrailMax = 0.044;
  double optimalTempC = 84.0;
  double optimalTempHalfWidthC = 28.0;
  double optimalPressurePsi = 32.0;
  double surfaceHeatCapacity = 1150.0;
  double coreHeatCapacity = 5400.0;
};

struct GarageSetup {
  std::array<double, 4> tirePressurePsi{28.0, 28.0, 30.0, 30.0};
  double frontCamberDeg = -2.2;
  double rearCamberDeg = -1.8;
  double frontToeDeg = -0.05;
  double rearToeDeg = 0.15;
  double frontSpringNPerM = 68000.0;
  double rearSpringNPerM = 92000.0;
  double frontBumpSlow = 5200.0, frontBumpFast = 2800.0;
  double frontReboundSlow = 7200.0, frontReboundFast = 3800.0;
  double rearBumpSlow = 6400.0, rearBumpFast = 3400.0;
  double rearReboundSlow = 8600.0, rearReboundFast = 4400.0;
  double damperKneeSpeedMs = 0.12;
  double frontArbNPerM = 26000.0;
  double rearArbNPerM = 20000.0;
  double frontRideHeightOffsetM = 0.0;
  double rearRideHeightOffsetM = 0.0;
  double brakeBiasFront = 0.64;
  double lsdPreloadNm = 65.0;
  double lsdPowerLock = 0.35;
  double lsdCoastLock = 0.45;
  double frontSplitterDeg = 2.0;
  double rearWingDeg = 5.0;
  int absLevel = 5;
  int tcLevel = 4;
  double fuelKg = 42.0;
  bool autoShift = true;
  bool autoBlip = true;
  double steeringLockDeg = 540.0;
};

struct CarSpec {
  std::string id;
  std::string name;
  std::string subtitle;
  std::string visualId;  // Optional base preset for a mod; empty uses id.
  int audioCylinders = 0;  // Zero inherits the preset's engine sound layout.
  int audioRearEngine = -1;  // -1 inherits placement, 0 front, 1 rear.
  DrivetrainLayout drivetrain = DrivetrainLayout::RWD;
  AspirationType aspiration = AspirationType::NA;
  AudioEngineProfile audioProfile = AudioEngineProfile::Flat6;
  double lengthM = 4.1;
  double widthM = 1.76;
  double heightM = 1.3;
  double dryMassKg = 1410.0;  // Model mass excluding adjustable fuel, not a published dry weight.
  Vec3 inertia{2150.0, 2480.0, 540.0};
  double frontAxleDistM = 1.45;
  double rearAxleDistM = 1.01;
  double frontTrackM = 1.59;
  double rearTrackM = 1.56;
  double cgHeightM = 0.44;
  double frontWheelRadiusM = 0.335;
  double rearWheelRadiusM = 0.348;
  double wheelInertiaKgM2 = 1.18;
  PacejkaParams frontTire;
  PacejkaParams rearTire;
  double suspRestLengthM = 0.22;
  double suspMaxCompressionM = 0.135;
  double suspMaxDroopM = 0.085;
  double bumpStopStiffnessNPerM = 220000.0;
  double frontCamberGainRadPerM = 0.22;
  double rearCamberGainRadPerM = 0.28;
  double frontRollCenterHeightM = 0.17;
  double rearRollCenterHeightM = 0.20;
  double ackermannFactor = 0.65;
  double maxSteerWheelRad = 27.0 * kDegToRad;
  double idleRpm = 1050.0;
  double redlineRpm = 8900.0;
  double revLimiterRpm = 9100.0;
  double flywheelInertiaKgM2 = 0.24;
  std::vector<std::pair<double, double>> torqueCurve;
  double engineBrakingNmAtRedline = 145.0;
  double awdFrontTorqueSplit = 0.0;
  std::vector<double> gearRatios;
  double reverseRatio = 3.45;
  double finalDrive = 3.97;
  double shiftTimeS = 0.095;
  double maxBrakeTorqueFrontNm = 4200.0;
  double maxBrakeTorqueRearNm = 2600.0;
  double handbrakeTorqueRearNm = 3200.0;
  double brakeRotorMassKg = 9.2;
  double brakeOptimalTempMinC = 110.0;
  double brakeFadeStartTempC = 650.0;
  double brakeFadeFullTempC = 890.0;
  double frontalAreaM2 = 2.08;
  double dragCoeffBase = 0.34;
  double downforceCoeffFrontBase = 0.14;
  double downforceCoeffRearBase = 0.24;
  double wingDragPerDeg = 0.008;
  double wingDownforcePerDeg = 0.032;
  GarageSetup defaultSetup;
};

struct DriverInput {
  double steer = 0.0;
  double throttle = 0.0;
  double brake = 0.0;
  double clutch = 0.0;
  double handbrake = 0.0;
  bool shiftUp = false;
  bool shiftDown = false;
  bool hasDirectGear = false;
  int directGear = 0;
};

struct TireThermalState {
  double surfaceTempC = 78.0;
  double coreTempC = 74.0;
  double relaxedSlipRatio = 0.0;
  double relaxedSlipAngle = 0.0;
};

struct BrakeCornerState {
  double rotorTempC = 110.0;
  double fadeFactor = 0.0;
};

struct PowertrainState {
  double rpm = 1050.0;
  int gear = 1;
  double shiftTimerS = 0.0;
  int pendingGear = 1;
  double blipTimerS = 0.0;
  bool revLimiterActive = false;
  double revLimiterTimerS = 0.0;
  double fuelKg = 42.0;
  bool lastShiftUp = false;
  bool lastShiftDown = false;
};

struct WheelTelemetry {
  double slipAngleDeg = 0.0;
  double slipRatio = 0.0;
  double loadN = 0.0;
  double fxN = 0.0;
  double fyN = 0.0;
  double mzNm = 0.0;
  double angularVelRadS = 0.0;
  double surfaceTempC = 78.0;
  double coreTempC = 74.0;
  double pressurePsi = 30.0;
  double gripFactor = 1.0;
  double brakeTempC = 110.0;
  double brakeFade = 0.0;
  double suspCompressionM = 0.0;
  double suspVelocityMs = 0.0;
  double camberDeg = 0.0;
  SurfaceType surfaceType = SurfaceType::AsphaltSmooth;
  bool inContact = false;
  double steerAngleRad = 0.0;
  Vec3 worldPos{};
  double spinAngleRad = 0.0;
};

struct TelemetryFrame {
  double simTimeS = 0.0;
  Vec3 pos{};
  Quat quat = Quat::Identity();
  Vec3 velWorld{};
  Vec3 angVelBody{};
  double speedMs = 0.0;
  double speedKmh = 0.0;
  double rpm = 1050.0;
  int gear = 1;
  double throttle = 0.0;
  double brake = 0.0;
  double clutch = 0.0;
  double steer = 0.0;
  double latG = 0.0;
  double longG = 0.0;
  double vertG = 1.0;
  double ffbTorqueNm = 0.0;
  double ffbNormalized = 0.0;
  double altitudeM = 0.0;
  double airDensityKgM3 = kSeaLevelAirDensity;
  double airDensityPct = 100.0;
  double ambientTempC = 15.0;
  double enginePowerFactor = 1.0;
  double trackS = 0.0;
  double trackProgress = 0.0;
  double lateralOffsetM = 0.0;
  double runTimeS = 0.0;
  int sectorIndex = 0;
  std::vector<double> sectorTimesS;
  bool finished = false;
  bool offTrack = false;
  bool isUpsideDown = false;
  bool absActive = false;
  bool tcActive = false;
  bool revLimiterActive = false;
  double fuelKg = 42.0;
  double downforceN = 0.0;
  double dragN = 0.0;
  uint32_t segmentFlags = 0;
  double wetness = 0.0;
  std::array<WheelTelemetry, 4> wheels{};
};

struct AtmosphereState {
  double altitudeM = 0.0;
  double tempK = 288.15;
  double tempC = 15.0;
  double pressurePa = 101325.0;
  double densityKgM3 = kSeaLevelAirDensity;
  double densityRatio = 1.0;
};

struct AeroResult {
  double dragN = 0.0;
  double downforceFrontN = 0.0;
  double downforceRearN = 0.0;
  double totalDownforceN = 0.0;
};

struct CornerSuspensionResult {
  double normalForceN = 0.0;
  double compressionM = 0.0;
  double velocityMs = 0.0;
  double camberRad = 0.0;
};

struct TireForceOutput {
  double fxN = 0.0;
  double fyN = 0.0;
  double mzNm = 0.0;
  double slipRatio = 0.0;
  double slipAngleRad = 0.0;
  double gripFactor = 1.0;
  double hotPressurePsi = 30.0;
};

struct ElectronicsOutput {
  std::array<double, 4> absScale{1.0, 1.0, 1.0, 1.0};
  bool absActive = false;
  double tcThrottleScale = 1.0;
  bool tcActive = false;
};

// All mutable tick state lives here. The car specification and route belong to
// the session, not to each rewind sample. Local forward is -Z, right +X, up +Y.
struct VehicleStateSnapshot {
  GarageSetup setup{};
  double wetness = 0.0;
  bool launchHold = false;
  double simTimeS = 0.0;
  double runTimeS = 0.0;
  bool runStarted = false;
  bool finished = false;
  double carS = 0.0;
  double carLateralOffsetM = 0.0;
  int sectorIndex = 0;
  std::vector<double> sectorTimesS;
  Vec3 pos{};
  Quat quat = Quat::Identity();
  Vec3 velWorld{};
  Vec3 angVelBody{};
  std::array<double, 4> wheelOmegas{};
  std::array<double, 4> wheelSpinAngles{};
  std::array<double, 4> prevSuspComp{};
  std::array<double, 4> wheelHintS{};
  std::array<TireThermalState, 4> tireThermals{};
  std::array<BrakeCornerState, 4> brakeStates{};
  PowertrainState powertrain{};

 private:
  friend class VehicleSim;
  // Filters with memory must rewind together with the rigid body.
  std::array<double, 4> wheelCompVel_{};
  double filtLatG_ = 0.0;
  double filtLongG_ = 0.0;
  double filtVertG_ = 1.0;
  double upsideDownTimerS_ = 0.0;

  // Cached outputs keep telemetry coherent before the first tick after a seek.
  double lastFfbTorqueNm_ = 0.0;
  bool lastOffTrack_ = false;
  bool lastUpsideDown_ = false;
  AtmosphereState atmo_{};
  AeroResult aeroOut_{};
  ElectronicsOutput elecOut_{};
  std::array<CornerSuspensionResult, 4> suspOut_{};
  std::array<TireForceOutput, 4> tireOut_{};
  std::array<TrackContactResult, 4> contacts_{};
  std::array<Vec3, 4> wheelWorldPos_{};
  std::array<double, 4> wheelSteerAngles_{};
  std::array<bool, 4> wheelInContact_{};
};

}  // namespace ApexEarth
