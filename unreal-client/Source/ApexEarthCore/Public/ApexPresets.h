#pragma once

#include <string>
#include <vector>

#include "ApexTypes.h"

namespace ApexEarth {

// Manual road cars. Power/torque anchors and dimensions inform the model; intermediate
// torque points, gearing, CG, tire, suspension, aero and assist tuning are simulator
// estimates, not factory maps. Default fuel is included in each target running mass.
inline constexpr double TorqueAtPower(double kW, double rpm) {
  return kW * 30000.0 / (kPi * rpm);
}

// MINI USA 2013 Coupe owner's manual, pp. 266–268, 271: 208 hp and 260 Nm.
// Use sustained torque, not the brief 280 Nm overboost, and the equipped manual mass.
// https://www.miniusa.com/content/dam/mini/PDF/archiveownermanuals/MY13/2013_MINI_Coupe_Roadster_Convertible_all_trims.pdf
inline CarSpec MakeMiniR58JcwSpec() {
  CarSpec c;
  c.id = "mini_r58_jcw";
  c.name = "2013 MINI John Cooper Works Coupe (R58)";
  c.subtitle = "1.6 L turbo I4 · 211 PS · 260 Nm · FWD · 6-speed";
  c.drivetrain = DrivetrainLayout::FWD;
  c.aspiration = AspirationType::TURBO;
  c.audioProfile = AudioEngineProfile::TurboI4;

  c.lengthM = 3.758;
  c.widthM = 1.683;
  c.heightM = 1.385;
  c.inertia = {1480.0, 1740.0, 410.0};
  c.frontAxleDistM = 0.962;
  c.rearAxleDistM = 1.505;
  c.frontTrackM = 1.453;
  c.rearTrackM = 1.461;
  c.cgHeightM = 0.48;
  c.frontWheelRadiusM = 0.308;
  c.rearWheelRadiusM = 0.308;
  c.wheelInertiaKgM2 = 0.88;

  c.frontTire = {
      1.26, 1.32, 11.6, 1.40, -0.22, 11.8, 1.26, -0.36,
      3600.0, 0.06, 0.13, 0.16, 0.045, 0.042, 80.0, 30.0, 34.0, 980.0, 4600.0,
  };
  c.rearTire = {
      1.22, 1.28, 11.4, 1.40, -0.24, 11.4, 1.24, -0.40,
      2600.0, 0.058, 0.13, 0.17, 0.042, 0.040, 78.0, 30.0, 32.0, 940.0, 4400.0,
  };

  c.suspRestLengthM = 0.21;
  c.suspMaxCompressionM = 0.13;
  c.suspMaxDroopM = 0.085;
  c.bumpStopStiffnessNPerM = 195000.0;
  c.frontCamberGainRadPerM = 0.19;
  c.rearCamberGainRadPerM = 0.25;
  c.frontRollCenterHeightM = 0.15;
  c.rearRollCenterHeightM = 0.19;
  c.ackermannFactor = 0.70;
  c.maxSteerWheelRad = 32.0 * kDegToRad;

  c.idleRpm = 850.0;
  c.redlineRpm = 6650.0;
  c.revLimiterRpm = 6850.0;
  c.flywheelInertiaKgM2 = 0.17;
  c.torqueCurve = {
      {850, 125}, {1500, 205}, {1750, 260}, {5500, 260},
      {6000, TorqueAtPower(155, 6000)}, {6400, 225}, {6800, 195}, {7100, 140},
  };
  c.engineBrakingNmAtRedline = 105.0;
  c.awdFrontTorqueSplit = 1.0;
  c.gearRatios = {3.308, 2.130, 1.483, 1.139, 0.949, 0.816};
  c.reverseRatio = 3.231;
  c.finalDrive = 3.706;
  c.shiftTimeS = 0.110;

  c.maxBrakeTorqueFrontNm = 3450.0;
  c.maxBrakeTorqueRearNm = 1850.0;
  c.handbrakeTorqueRearNm = 3600.0;
  c.brakeRotorMassKg = 7.8;
  c.brakeOptimalTempMinC = 75.0;
  c.brakeFadeStartTempC = 610.0;
  c.brakeFadeFullTempC = 840.0;

  c.frontalAreaM2 = 1.94;
  c.dragCoeffBase = 0.33;
  c.downforceCoeffFrontBase = 0.06;
  c.downforceCoeffRearBase = 0.11;
  c.wingDragPerDeg = 0.006;
  c.wingDownforcePerDeg = 0.022;

  GarageSetup s;
  s.tirePressurePsi = {34.0, 34.0, 32.0, 32.0};
  s.frontCamberDeg = -1.8;
  s.rearCamberDeg = -1.5;
  s.frontToeDeg = -0.08;
  s.rearToeDeg = 0.10;
  s.frontSpringNPerM = 54000.0;
  s.rearSpringNPerM = 48000.0;
  s.frontBumpSlow = 4200.0;
  s.frontBumpFast = 2200.0;
  s.frontReboundSlow = 5800.0;
  s.frontReboundFast = 3000.0;
  s.rearBumpSlow = 3900.0;
  s.rearBumpFast = 2000.0;
  s.rearReboundSlow = 5300.0;
  s.rearReboundFast = 2800.0;
  s.frontArbNPerM = 21000.0;
  s.rearArbNPerM = 24000.0;
  s.brakeBiasFront = 0.68;
  s.lsdPreloadNm = 55.0;
  s.lsdPowerLock = 0.45;
  s.lsdCoastLock = 0.20;
  s.frontSplitterDeg = 1.0;
  s.rearWingDeg = 3.0;
  s.absLevel = 4;
  s.tcLevel = 3;
  s.fuelKg = 35.0;
  s.steeringLockDeg = 460.0;
  c.dryMassKg = 1230.0 - s.fuelKg;
  c.defaultSetup = s;
  return c;
}

// Porsche Museum: 2,849 cc, 331 kW. Stuttcars: 369 lb-ft at 5,000 rpm.
// https://newsroom.porsche.com/en/press-kits/Porsche-Museum/Porsche-959-Coup%C3%A9.html
// https://www.stuttcars.com/porsche-959-komfort-1986-1993/
// Approximate dimensions and mass: https://es.wikipedia.org/wiki/Porsche_959
inline CarSpec MakePorsche959Spec() {
  CarSpec c;
  c.id = "porsche_959";
  c.name = "1987 Porsche 959";
  c.subtitle = "2.85 L twin-turbo flat-six · 450 PS · 500 Nm · AWD · 6-speed";
  c.drivetrain = DrivetrainLayout::AWD;
  c.aspiration = AspirationType::TURBO;
  c.audioProfile = AudioEngineProfile::Flat6;

  c.lengthM = 4.260;
  c.widthM = 1.840;
  c.heightM = 1.280;
  c.inertia = {2080.0, 2380.0, 520.0};
  c.frontAxleDistM = 1.318;
  c.rearAxleDistM = 0.954;
  c.frontTrackM = 1.504;
  c.rearTrackM = 1.550;
  c.cgHeightM = 0.44;
  c.frontWheelRadiusM = 0.322;
  c.rearWheelRadiusM = 0.320;
  c.wheelInertiaKgM2 = 1.04;

  c.frontTire = {
      1.30, 1.34, 11.8, 1.40, -0.22, 11.5, 1.26, -0.35,
      3600.0, 0.060, 0.14, 0.18, 0.044, 0.045, 82.0, 28.0, 34.0, 1120.0, 5200.0,
  };
  c.rearTire = {
      1.38, 1.44, 12.2, 1.40, -0.22, 12.8, 1.26, -0.38,
      4600.0, 0.056, 0.14, 0.18, 0.042, 0.047, 84.0, 28.0, 36.0, 1240.0, 5800.0,
  };

  c.suspRestLengthM = 0.23;
  c.suspMaxCompressionM = 0.145;
  c.suspMaxDroopM = 0.095;
  c.bumpStopStiffnessNPerM = 215000.0;
  c.frontCamberGainRadPerM = 0.24;
  c.rearCamberGainRadPerM = 0.28;
  c.frontRollCenterHeightM = 0.16;
  c.rearRollCenterHeightM = 0.19;
  c.ackermannFactor = 0.64;
  c.maxSteerWheelRad = 28.0 * kDegToRad;

  c.idleRpm = 950.0;
  c.redlineRpm = 7200.0;
  c.revLimiterRpm = 7450.0;
  c.flywheelInertiaKgM2 = 0.22;
  c.torqueCurve = {
      {950, 195},
      {2000, 285},
      {3000, 365},
      {4000, 435},
      {4500, 490},
      {5000, 500},
      {5800, 498},
      {6500, TorqueAtPower(331, 6500)},
      {7200, 425},
      {7550, 340},
  };
  c.engineBrakingNmAtRedline = 140.0;
  c.awdFrontTorqueSplit = 0.40;  // Nominal split; not a reproduction of the PSK controller.
  c.gearRatios = {3.50, 2.06, 1.41, 1.04, 0.81, 0.65};
  c.reverseRatio = 3.25;
  c.finalDrive = 4.125;
  c.shiftTimeS = 0.115;

  c.maxBrakeTorqueFrontNm = 4100.0;
  c.maxBrakeTorqueRearNm = 2650.0;
  c.handbrakeTorqueRearNm = 3100.0;
  c.brakeRotorMassKg = 9.0;
  c.brakeOptimalTempMinC = 95.0;
  c.brakeFadeStartTempC = 640.0;
  c.brakeFadeFullTempC = 875.0;

  c.frontalAreaM2 = 1.90;
  c.dragCoeffBase = 0.31;
  c.downforceCoeffFrontBase = 0.08;
  c.downforceCoeffRearBase = 0.14;
  c.wingDragPerDeg = 0.006;
  c.wingDownforcePerDeg = 0.025;

  GarageSetup s;
  s.tirePressurePsi = {34.0, 34.0, 36.0, 36.0};
  s.frontCamberDeg = -1.9;
  s.rearCamberDeg = -2.1;
  s.frontToeDeg = -0.04;
  s.rearToeDeg = 0.14;
  s.frontSpringNPerM = 64000.0;
  s.rearSpringNPerM = 84000.0;
  s.frontBumpSlow = 5000.0;
  s.frontBumpFast = 2700.0;
  s.frontReboundSlow = 6900.0;
  s.frontReboundFast = 3600.0;
  s.rearBumpSlow = 6000.0;
  s.rearBumpFast = 3200.0;
  s.rearReboundSlow = 8100.0;
  s.rearReboundFast = 4200.0;
  s.frontArbNPerM = 25000.0;
  s.rearArbNPerM = 22000.0;
  s.brakeBiasFront = 0.63;
  s.lsdPreloadNm = 75.0;
  s.lsdPowerLock = 0.45;
  s.lsdCoastLock = 0.35;
  s.frontSplitterDeg = 1.5;
  s.rearWingDeg = 3.5;
  s.absLevel = 5;
  s.tcLevel = 2;
  s.fuelKg = 48.0;
  s.steeringLockDeg = 540.0;
  c.dryMassKg = 1450.0 - s.fuelKg;
  c.defaultSetup = s;
  return c;
}

// BMW M: 1,990 cc, 125 kW at 5,800 rpm, 240 Nm at 4,000 rpm, 1,080 kg curb.
// 4,220 x 1,630 mm body, 185/70 HR13 tires; axle tracks are approximate.
// https://www.bmw-m.com/en/topics/magazine-article-pool/bmw-2002-turbo-e20.html
// 02 chassis wheelbase and gearbox options: https://en.wikipedia.org/wiki/BMW_02_Series
inline CarSpec MakeBmw2002TurboSpec() {
  CarSpec c;
  c.id = "bmw_2002_turbo";
  c.name = "1974 BMW 2002 Turbo";
  c.subtitle = "2.0 L turbo I4 · 170 PS · 240 Nm · RWD · 4-speed";
  c.drivetrain = DrivetrainLayout::RWD;
  c.aspiration = AspirationType::TURBO;
  c.audioProfile = AudioEngineProfile::TurboI4;
  c.lengthM = 4.220;
  c.widthM = 1.630;
  c.heightM = 1.410;
  c.inertia = {1460.0, 1670.0, 405.0};
  c.frontAxleDistM = 1.175;
  c.rearAxleDistM = 1.325;
  c.frontTrackM = 1.375;
  c.rearTrackM = 1.362;
  c.cgHeightM = 0.54;
  c.frontWheelRadiusM = c.rearWheelRadiusM = 0.295;
  c.wheelInertiaKgM2 = 0.82;
  c.frontTire = {
      0.96, 0.98, 9.8, 1.34, -0.20, 8.9, 1.25, -0.27,
      2800.0, 0.075, 0.18, 0.23, 0.038, 0.048, 68.0, 34.0, 31.0, 960.0, 4350.0,
  };
  c.rearTire = c.frontTire;
  c.rearTire.fzNominal = 2500.0;
  c.suspRestLengthM = 0.25;
  c.suspMaxCompressionM = 0.165;
  c.suspMaxDroopM = 0.10;
  c.bumpStopStiffnessNPerM = 165000.0;
  c.frontCamberGainRadPerM = 0.13;
  c.rearCamberGainRadPerM = 0.31;
  c.maxSteerWheelRad = 31.0 * kDegToRad;

  // Approximate the late boost onset by RPM; no transient turbo model.
  c.idleRpm = 900.0;
  c.redlineRpm = 6400.0;
  c.revLimiterRpm = 6600.0;
  c.flywheelInertiaKgM2 = 0.23;
  c.torqueCurve = {
      {900, 105}, {1800, 132}, {2900, 151}, {3500, 179}, {4000, 240},
      {4900, 230}, {5800, TorqueAtPower(125, 5800)}, {6400, 179}, {6800, 135},
  };
  c.engineBrakingNmAtRedline = 83.0;
  c.gearRatios = {3.764, 2.090, 1.320, 1.000};
  c.reverseRatio = 4.096;
  c.finalDrive = 3.36;
  c.shiftTimeS = 0.26;
  c.maxBrakeTorqueFrontNm = 1820.0;
  c.maxBrakeTorqueRearNm = 1000.0;
  c.handbrakeTorqueRearNm = 1600.0;
  c.brakeRotorMassKg = 5.7;
  c.brakeOptimalTempMinC = 48.0;
  c.brakeFadeStartTempC = 430.0;
  c.brakeFadeFullTempC = 660.0;
  c.frontalAreaM2 = 1.90;
  c.dragCoeffBase = 0.42;
  c.downforceCoeffFrontBase = 0.01;
  c.downforceCoeffRearBase = 0.02;

  auto& s = c.defaultSetup;
  s.tirePressurePsi = {27.0, 27.0, 28.0, 28.0};
  s.frontCamberDeg = -0.65;
  s.rearCamberDeg = -1.1;
  s.frontToeDeg = 0.07;
  s.rearToeDeg = 0.12;
  s.frontSpringNPerM = 30000.0;
  s.rearSpringNPerM = 27500.0;
  s.frontBumpSlow = 2400.0;
  s.frontBumpFast = 1500.0;
  s.frontReboundSlow = 3600.0;
  s.frontReboundFast = 1900.0;
  s.rearBumpSlow = 2250.0;
  s.rearBumpFast = 1300.0;
  s.rearReboundSlow = 3300.0;
  s.rearReboundFast = 1750.0;
  s.frontArbNPerM = 15500.0;
  s.rearArbNPerM = 10200.0;
  s.brakeBiasFront = 0.65;
  s.lsdPreloadNm = 42.0;
  s.lsdPowerLock = 0.40;
  s.lsdCoastLock = 0.22;
  s.frontSplitterDeg = s.rearWingDeg = 0.0;
  s.absLevel = s.tcLevel = 0;
  s.steeringLockDeg = 620.0;
  s.fuelKg = 36.0;
  c.dryMassKg = 1080.0 - s.fuelKg;
  return c;
}

// US B13 SR20DE: 140 SAE hp, 132 lb-ft (179 Nm), 7,500 rpm limit.
// https://www.se-r.net/about/sentra_se-r/specs.html
// https://www.autodetective.com/directory/1993/nissan/sentra/trim/se-r/
inline CarSpec MakeSentraSer1993Spec() {
  CarSpec c;
  c.id = "sentra_ser_1993";
  c.name = "1993 Nissan Sentra SE-R (B13)";
  c.subtitle = "2.0 L SR20DE I4 · 140 hp · 132 lb-ft · FWD · 5-speed";
  c.drivetrain = DrivetrainLayout::FWD;
  c.aspiration = AspirationType::NA;
  c.audioProfile = AudioEngineProfile::NaturalI4;
  c.lengthM = 4.326;
  c.widthM = 1.669;
  c.heightM = 1.346;
  c.inertia = {1530.0, 1750.0, 418.0};
  c.frontAxleDistM = 0.924;
  c.rearAxleDistM = 1.507;
  c.frontTrackM = 1.435;
  c.rearTrackM = 1.410;
  c.cgHeightM = 0.51;
  c.frontWheelRadiusM = c.rearWheelRadiusM = 0.289;
  c.wheelInertiaKgM2 = 0.78;
  c.frontTire = {
      1.03, 1.08, 10.6, 1.36, -0.20, 10.3, 1.25, -0.28,
      3400.0, 0.07, 0.15, 0.20, 0.04, 0.042, 72.0, 32.0, 34.0, 930.0, 4200.0,
  };
  c.rearTire = c.frontTire;
  c.rearTire.fzNominal = 2100.0;
  c.rearTire.optimalPressurePsi = 32.0;
  c.suspRestLengthM = 0.23;
  c.suspMaxCompressionM = 0.15;
  c.bumpStopStiffnessNPerM = 175000.0;
  c.frontCamberGainRadPerM = 0.16;
  c.rearCamberGainRadPerM = 0.18;
  c.maxSteerWheelRad = 32.0 * kDegToRad;

  c.idleRpm = 800.0;
  c.redlineRpm = 7300.0;
  c.revLimiterRpm = 7500.0;
  c.flywheelInertiaKgM2 = 0.16;
  c.torqueCurve = {
      {800, 90}, {1800, 134}, {3000, 155}, {4200, 170}, {4800, 179},
      {5600, 172}, {6400, TorqueAtPower(140 * 0.7457, 6400)}, {7000, 137}, {7600, 112},
  };
  c.engineBrakingNmAtRedline = 76.0;
  c.awdFrontTorqueSplit = 1.0;
  c.gearRatios = {3.333, 1.826, 1.286, 0.975, 0.756};
  c.reverseRatio = 3.417;
  c.finalDrive = 4.176;
  c.shiftTimeS = 0.185;
  c.maxBrakeTorqueFrontNm = 2240.0;
  c.maxBrakeTorqueRearNm = 1170.0;
  c.handbrakeTorqueRearNm = 2050.0;
  c.brakeRotorMassKg = 5.4;
  c.brakeOptimalTempMinC = 55.0;
  c.brakeFadeStartTempC = 500.0;
  c.brakeFadeFullTempC = 730.0;
  c.frontalAreaM2 = 1.88;
  c.dragCoeffBase = 0.34;
  c.downforceCoeffFrontBase = c.downforceCoeffRearBase = 0.0;

  auto& s = c.defaultSetup;
  s.tirePressurePsi = {30.0, 30.0, 28.0, 28.0};
  s.frontCamberDeg = -1.1;
  s.rearCamberDeg = -0.95;
  s.frontToeDeg = -0.03;
  s.rearToeDeg = 0.08;
  s.frontSpringNPerM = 38500.0;
  s.rearSpringNPerM = 29500.0;
  s.frontBumpSlow = 3050.0;
  s.frontBumpFast = 1750.0;
  s.frontReboundSlow = 4350.0;
  s.frontReboundFast = 2300.0;
  s.rearBumpSlow = 2400.0;
  s.rearBumpFast = 1420.0;
  s.rearReboundSlow = 3600.0;
  s.rearReboundFast = 1900.0;
  s.frontArbNPerM = 16500.0;
  s.rearArbNPerM = 14500.0;
  s.brakeBiasFront = 0.68;
  s.lsdPreloadNm = 8.0;
  s.lsdPowerLock = 0.28;
  s.lsdCoastLock = 0.08;
  s.frontSplitterDeg = s.rearWingDeg = 0.0;
  s.absLevel = s.tcLevel = 0;
  s.steeringLockDeg = 535.0;
  s.fuelKg = 32.0;
  c.dryMassKg = 1120.0 - s.fuelKg;  // 2,469 lb manual, rounded.
  return c;
}

inline std::vector<std::string> GetHeroCarIds() {
  return {"mini_r58_jcw", "porsche_959", "bmw_2002_turbo", "sentra_ser_1993"};
}

inline CarSpec GetCarPreset(const std::string& id) {
  if (id == "mini_r58_jcw") return MakeMiniR58JcwSpec();
  if (id == "bmw_2002_turbo") return MakeBmw2002TurboSpec();
  if (id == "sentra_ser_1993") return MakeSentraSer1993Spec();
  // Retain the original 959 fallback for unknown / obsolete saved IDs.
  return MakePorsche959Spec();
}

}  // namespace ApexEarth
