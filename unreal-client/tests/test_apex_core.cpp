#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <string>
#include <vector>

#include "ApexPresets.h"
#include "ApexVehicleSim.h"
#include "RmTrackLoader.h"

namespace {
namespace fs = std::filesystem;
using namespace ApexEarth;

#define CHECK(cond, msg)                                                                        \
  do {                                                                                          \
    if (!(cond)) {                                                                              \
      std::cerr << "[FAIL] " << msg << " (" << #cond << ") at line " << __LINE__ << "\n";       \
      std::exit(1);                                                                             \
    }                                                                                           \
  } while (false)

struct RoadCar {
  const char* id;
  DrivetrainLayout layout;
  int gears;
  double wheelbase;
  double torqueNm, torqueRpm;
  double powerKw, powerRpm;
  double minT100, maxT100;  // Broad simulation sanity limits, not published acceleration tests.
};

constexpr std::array<RoadCar, 4> kCars{{
    {"mini_r58_jcw", DrivetrainLayout::FWD, 6, 2.467, 260, 1750, 155, 6000, 4.5, 7.8},
    {"porsche_959", DrivetrainLayout::AWD, 6, 2.272, 500, 5000, 331, 6500, 2.8, 4.6},
    {"bmw_2002_turbo", DrivetrainLayout::RWD, 4, 2.500, 240, 4000, 125, 5800, 6.0, 9.5},
    {"sentra_ser_1993", DrivetrainLayout::FWD, 5, 2.431, 179, 4800, 104.4, 6400, 6.8, 10.0},
}};

void CheckSpec(const RoadCar& expected, const CarSpec& car) {
  CHECK(car.id == expected.id && car.drivetrain == expected.layout, expected.id);
  CHECK(car.gearRatios.size() == static_cast<size_t>(expected.gears), car.id << " manual gearbox");
  CHECK(std::abs(car.frontAxleDistM + car.rearAxleDistM - expected.wheelbase) < 1e-6, car.id << " wheelbase");
  CHECK(car.widthM > std::max(car.frontTrackM, car.rearTrackM) && car.lengthM > expected.wheelbase,
        car.id << " axle geometry fits body");
  CHECK((car.aspiration == AspirationType::NA) == (car.id == "sentra_ser_1993"), car.id << " aspiration");
  double lastRpm = 0;
  bool torqueAnchor = false, powerAnchor = false;
  for (const auto& [rpm, torque] : car.torqueCurve) {
    const double kW = rpm * torque / 9549.2966;
    CHECK(rpm > lastRpm && torque > 0, car.id << " ordered torque curve");
    CHECK(torque <= expected.torqueNm && kW <= expected.powerKw + 0.1, car.id << " output envelope");
    if (rpm == expected.torqueRpm) torqueAnchor = torque == expected.torqueNm;
    if (rpm == expected.powerRpm) powerAnchor = std::abs(kW - expected.powerKw) < 0.1;
    lastRpm = rpm;
  }
  CHECK(torqueAnchor && powerAnchor, car.id << " rated torque and power represented");
}

void CheckPerformance(const RoadCar& expected, const CarSpec& car) {
  const auto track = CreateFlatTestTrack();
  VehicleSim sim(car, track);
  DriverInput hold{};
  hold.brake = 0.25;
  for (int i = 0; i < 2000; ++i) sim.Step(hold);
  const auto t = sim.GetTelemetryFrame(hold);
  const double front = t.wheels[0].loadN + t.wheels[1].loadN;
  const double total = front + t.wheels[2].loadN + t.wheels[3].loadN;
  CHECK(std::abs(total / ((car.dryMassKg + t.fuelKg) * kGravity) - 1.0) < 0.02, car.id << " static support");
  CHECK(std::abs(front / total - car.rearAxleDistM / expected.wheelbase) < 0.015, car.id << " CG load balance");
  if (car.id == "mini_r58_jcw") CHECK(front / total > 0.56 && front / total < 0.66, "MINI front bias");

  DriverInput gas{};
  gas.throttle = 1.0;
  double t100 = -1, t200 = -1;
  for (int i = 1; i <= 16000; ++i) {
    sim.Step(gas);
    const double kmh = -sim.velWorld.z * 3.6;
    if (t100 < 0 && kmh >= 100) t100 = i * kFixedDt;
    if (t200 < 0 && kmh >= 200) t200 = i * kFixedDt;
    if (i == 12000 && car.id == "mini_r58_jcw") CHECK(kmh > 145, "MINI 12-second acceleration");
  }
  CHECK(t100 > expected.minT100 && t100 < expected.maxT100, car.id << " 0–100: " << t100);
  if (car.id == "porsche_959") {
    CHECK(t200 > 9 && t200 < 16 && -sim.velWorld.z * 3.6 > 215, "959 high-speed acceleration");
  }

  const auto stoppingDistance = [&](double wetness) {
    sim.SetWetness(wetness);
    sim.ResetAtS(50, 100.0 / 3.6, 80);
    DriverInput brake{};
    brake.clutch = brake.brake = 1.0;
    for (int i = 0; i < 8000 && sim.velWorld.Length() >= 0.4; ++i) sim.Step(brake);
    CHECK(sim.velWorld.Length() < 0.4, car.id << " stopped");
    return sim.carS - 50;
  };
  const double dry = stoppingDistance(0), wet = stoppingDistance(1);
  CHECK(dry > 25 && dry < 60 && wet > dry * 1.18, car.id << " wet braking penalty");

  const auto coast = [&](double wetness) {
    sim.SetWetness(wetness);
    sim.ResetAtS(50, 100.0 / 3.6);
    DriverInput clutch{};
    clutch.clutch = 1.0;
    for (int i = 0; i < 2000; ++i) sim.Step(clutch);
    return -sim.velWorld.z * 3.6;
  };
  const double dryCoast = coast(0), rainCoast = coast(1);
  CHECK(rainCoast < dryCoast && rainCoast > 94 && dryCoast < 100, car.id << " rain must not act like hard braking");
  std::cout << "  " << car.id << ": 0–100 " << t100 << " s, 100–0 dry/wet " << dry << "/" << wet << " m\n";
}

void CheckGridAndFinish(const CarSpec& car) {
  for (double grade : {-0.15, 0.0, 0.15}) {
    // A fractional tail beyond the last uniform sample is normal on compiled roads.
    const auto track = CreateFlatTestTrack(101.25, 4.0, 0.0, grade);
    VehicleSim sim(car, track);
    sim.SetLaunchHold(true);
    const Vec3 grid = sim.pos;
    DriverInput gas{};
    gas.throttle = 0.9;
    for (int i = 0; i < 1300; ++i) sim.Step(gas);
    CHECK(sim.powertrain.rpm > 5000 && sim.velWorld.LengthSq() == 0 && (sim.pos - grid).LengthSq() == 0,
          car.id << " grid lock on grade " << grade);
    CHECK(sim.carS == 10 && sim.runTimeS == 0 && !sim.runStarted, "Grid clock/station");
    sim.SetLaunchHold(false);
    sim.Step(gas);
    CHECK(sim.powertrain.gear == 1 && sim.powertrain.shiftTimerS == 0, "No free-rev upshift on release");
    for (int i = 0; i < 12000 && !sim.finished; ++i) {
      sim.Step(gas);
      const double cgS = Clamp(-sim.pos.z * std::hypot(1.0, grade), 0.0, track.lengthM);
      CHECK(std::abs(sim.carS - cgS) < 1e-4, car.id << " CG station on grade " << grade);
      CHECK(std::abs(sim.carLateralOffsetM - sim.pos.x) < 1e-6, "CG lateral position");
      CHECK(sim.finished == (cgS >= track.lengthM), "Finish exactly when CG crosses");
    }
    CHECK(sim.finished && sim.sectorTimesS.size() == 3, car.id << " timed finish");
    const auto times = sim.sectorTimesS;
    CHECK(times[0] > 0 && times[0] < times[1] && times[1] < times[2], "Cumulative sector times");
    for (int i = 0; i < 100; ++i) sim.Step(gas);
    CHECK(sim.runTimeS == times.back() && sim.sectorTimesS == times, "Finish clock stays frozen");
  }
}

bool SameFrame(const TelemetryFrame& a, const TelemetryFrame& b) {
  for (int i = 0; i < 4; ++i) {
    const auto& x = a.wheels[i];
    const auto& y = b.wheels[i];
    if (x.suspVelocityMs != y.suspVelocityMs || x.loadN != y.loadN || x.fxN != y.fxN ||
        x.surfaceTempC != y.surfaceTempC || x.slipRatio != y.slipRatio || x.angularVelRadS != y.angularVelRadS ||
        (x.worldPos - y.worldPos).LengthSq() != 0) return false;
  }
  return a.simTimeS == b.simTimeS && a.runTimeS == b.runTimeS && a.trackS == b.trackS &&
         (a.pos - b.pos).LengthSq() == 0 && (a.velWorld - b.velWorld).LengthSq() == 0 &&
         a.gear == b.gear && a.rpm == b.rpm && a.fuelKg == b.fuelKg && a.wetness == b.wetness &&
         a.latG == b.latG && a.longG == b.longG && a.vertG == b.vertG && a.ffbTorqueNm == b.ffbTorqueNm &&
         a.isUpsideDown == b.isUpsideDown && a.sectorTimesS == b.sectorTimesS;
}

void CheckRewind(const CarSpec& car) {
  VehicleSim sim(car, CreateFlatTestTrack(1000, 200, 1800, 0.04, SurfaceType::AsphaltRough));
  DriverInput gas{};
  gas.throttle = 1;
  gas.steer = 0.08;
  sim.SetWetness(0.4);
  for (int i = 0; i < 2400; ++i) sim.Step(gas);
  const auto snap = sim.CaptureSnapshot();
  const auto now = sim.GetTelemetryFrame(gas);
  for (int i = 0; i < 450; ++i) sim.Step(gas);
  const auto later = sim.GetTelemetryFrame(gas);
  CHECK(later.trackS > now.trackS + 1, "Non-trivial replay");
  sim.SetLaunchHold(true);
  sim.SetWetness(0.0);
  sim.RestoreSnapshot(snap);
  CHECK(SameFrame(now, sim.GetTelemetryFrame(gas)), car.id << " immediate seek telemetry");
  for (int i = 0; i < 450; ++i) sim.Step(gas);
  CHECK(SameFrame(later, sim.GetTelemetryFrame(gas)), car.id << " exact replay after suspension filtering");
}

void CheckRecovery(const CarSpec& car) {
  VehicleSim sim(car, CreateFlatTestTrack());
  sim.ResetAtS(100, 15, 80);
  sim.quat = {0, 0, 1, 0};
  sim.pos.y = car.heightM - car.cgHeightM + 0.025;
  DriverInput gas{};
  gas.throttle = 1;
  for (int i = 0; i < 1200; ++i) sim.Step(gas);
  const auto mid = sim.GetTelemetryFrame(gas);
  CHECK(mid.isUpsideDown && mid.speedMs < 10.5, car.id << " inverted car scrapes, cannot drive");
  const auto inverted = sim.CaptureSnapshot();
  for (int i = 0; i < 3200; ++i) sim.Step({});
  const auto end = sim.GetTelemetryFrame({});
  CHECK(!end.isUpsideDown && end.wheels[0].inContact, car.id << " automatic rollover recovery");
  sim.RestoreSnapshot(inverted);
  for (int i = 0; i < 3200; ++i) sim.Step({});
  CHECK(SameFrame(end, sim.GetTelemetryFrame({})), "Rewind restores the rollover timer");
}

void CheckAltitude() {
  const auto mountain = CreateFlatTestTrack(2000, 4.0, 2800);
  const auto na = VehicleSim(MakeSentraSer1993Spec(), mountain).GetTelemetryFrame({});
  const auto turbo = VehicleSim(MakeBmw2002TurboSpec(), mountain).GetTelemetryFrame({});
  CHECK(na.airDensityPct < 80 && na.airDensityPct > 70, "High-altitude air density before first tick");
  CHECK(na.enginePowerFactor < turbo.enginePowerFactor && turbo.enginePowerFactor < 1.0,
        "Naturally aspirated B13 loses more power at altitude");
}

void CheckTrackQuery() {
  CHECK(!TrackQuery{}.QueryContact(0, 0, 0).valid, "Empty track has no contacts");
  auto track = CreateFlatTestTrack(101.25, 4.0);
  TrackQuery query(track);
  CHECK(query.SampleAtS(999).z == -101.25 && query.SampleAtS(-5).s == 0, "Clamped fractional endpoint");
  CHECK(query.QueryContact(4.2, -55, 55).surfaceType == SurfaceType::RumbleStrip, "Outside curb");
  const auto wall = query.QueryContact(-10, -75, 5);
  CHECK(wall.s == 75 && wall.barrierNormalX > 0 && wall.barrierPenetrationM > 0, "Distant hint and wall normal");
  for (bool hasSplits : {true, false}) {
    track.sectorSplitsM = hasSplits ? std::vector<double>{40, 60, 89.25} : std::vector<double>{};
    VehicleSim sim(MakeMiniR58JcwSpec(), track);
    sim.ResetAtS(10, 22);
    DriverInput clutch{};
    clutch.clutch = 1;
    for (int i = 0; i < 6000 && !sim.finished; ++i) sim.Step(clutch);
    const double finish = hasSplits ? 89.25 : track.lengthM;
    CHECK(sim.finished && sim.carS >= finish && sim.carS < finish + 0.03, "Last gate or endpoint finish");
    CHECK(sim.GetTelemetryFrame(clutch).trackProgress == 1, "Finish progress includes the run-out convention");
  }
}

void CheckCompiledRoutes(const fs::path& directory) {
  CHECK(fs::is_directory(directory), "Missing compiled routes: " << directory);
  std::vector<fs::path> paths;
  for (const auto& entry : fs::directory_iterator(directory)) {
    if (entry.is_directory() && fs::exists(entry.path() / "meta.json")) paths.push_back(entry.path());
  }
  CHECK(!paths.empty(), "No compiled routes found");
  std::sort(paths.begin(), paths.end());
  TrackData bench;
  for (const auto& path : paths) {
    LoadedTrackPackage pkg;
    std::string error;
    const auto utf8 = path.u8string();
    CHECK(LoadRmTrackFromDirectory({utf8.begin(), utf8.end()}, pkg, error), error);
    CHECK(pkg.track.sampleCount > 100, "Real route must have >100 samples");
    CHECK(pkg.roadMeshCm.vertices.size() == static_cast<size_t>(pkg.track.sampleCount) * 2, "Road mesh size");
    CHECK(!pkg.cutoutsCm.empty(), "Cesium road cutout rings");
    if (fs::exists(path / "terrain.bin")) CHECK(!pkg.terrain.indices.empty(), "RMTR v1 terrain loaded");
    VehicleSim sim(MakeSentraSer1993Spec(), pkg.track);
    sim.ResetAtS(sim.trackQuery.FinishS() - 4, 12);
    for (int i = 0; i < 1000 && !sim.finished; ++i) sim.Step({});
    CHECK(sim.finished && sim.GetTelemetryFrame({}).trackProgress == 1, pkg.track.name << " timed finish");
    if (bench.samples.empty()) bench = std::move(pkg.track);
  }
  std::cout << "  Loaded and crossed finish on " << paths.size() << " compiled routes\n";
  VehicleSim sim(MakePorsche959Spec(), bench);
  DriverInput driver{};
  driver.throttle = 0.72;
  driver.steer = 0.04;
  const auto start = std::chrono::steady_clock::now();
  for (int i = 0; i < 100000; ++i) sim.Step(driver);
  const auto ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  CHECK(std::isfinite(sim.pos.LengthSq()) && std::abs(sim.simTimeS - 100) < 1e-7, "100 simulated seconds");
  std::cout << "  Benchmark: 100,000 ticks in " << ms << " ms (" << (100000.0 / ms) << "x real-time)\n";
  CHECK(ms < 1500, "Native release benchmark must run substantially faster than real time");
}
}  // namespace

int main(int argc, char** argv) {
  std::cout << "=== ApexEarthCore C++20 1000 Hz verification ===\n";
  const auto ids = GetHeroCarIds();
  CHECK(ids.size() == kCars.size(), "Exactly four road cars");
  for (size_t i = 0; i < ids.size(); ++i) {
    CHECK(ids[i] == kCars[i].id, "Garage order");
    const auto car = GetCarPreset(ids[i]);
    CheckSpec(kCars[i], car);
    CheckPerformance(kCars[i], car);
    CheckGridAndFinish(car);
    CheckRewind(car);
    CheckRecovery(car);
  }
  CheckAltitude();
  CheckTrackQuery();
  CheckCompiledRoutes(argc > 1 ? argv[1] : "../track-compiler/compiled");
  std::cout << "=== ALL C++20 NATIVE CHECKS PASSED ===\n";
  return 0;
}
