#include "ApexVehicleSim.h"

#include <algorithm>
#include <cmath>

namespace ApexEarth {

namespace {

constexpr double kT0 = 288.15;
constexpr double kP0 = 101325.0;
constexpr double kLapse = 0.0065;
constexpr double kRAir = 287.05287;
constexpr double kIsaExp = kGravity / (kRAir * kLapse);
constexpr double kIronSpecificHeat = 490.0;
constexpr double kRpmToRadS = (2.0 * kPi) / 60.0;
constexpr double kRadSToRpm = 60.0 / (2.0 * kPi);

AtmosphereState ComputeAtmosphere(double altitudeM) {
  const double h = Clamp(altitudeM, -500.0, 11000.0);
  const double tempK = kT0 - kLapse * h;
  const double pressurePa = kP0 * std::pow(tempK / kT0, kIsaExp);
  const double densityKgM3 = pressurePa / (kRAir * tempK);
  return {h, tempK, tempK - 273.15, pressurePa, densityKgM3, densityKgM3 / kSeaLevelAirDensity};
}

double ComputeAltitudePowerFactor(double densityRatio, AspirationType asp) {
  if (asp == AspirationType::NA) {
    return Clamp(1.08 * densityRatio - 0.08, 0.45, 1.06);
  }
  const double deficit = 1.0 - densityRatio;
  return Clamp(1.0 - deficit * 0.28, 0.75, 1.03);
}

AeroResult EvaluateAero(const CarSpec& spec, const GarageSetup& setup, double forwardSpeedMs, double airDensity, double pitchRad) {
  const double v = std::max(0.0, forwardSpeedMs);
  const double q = 0.5 * airDensity * v * v * spec.frontalAreaM2;
  const double cd = spec.dragCoeffBase + setup.rearWingDeg * spec.wingDragPerDeg + setup.frontSplitterDeg * spec.wingDragPerDeg * 0.35;
  const double pitchShift = Clamp(-pitchRad * 3.5, -0.18, 0.18);
  const double clF = (spec.downforceCoeffFrontBase + setup.frontSplitterDeg * spec.wingDownforcePerDeg * 0.65) * (1.0 + pitchShift);
  const double clR = (spec.downforceCoeffRearBase + setup.rearWingDeg * spec.wingDownforcePerDeg) * (1.0 - pitchShift * 0.5);
  AeroResult out;
  out.dragN = q * cd;
  out.downforceFrontN = std::max(0.0, q * clF);
  out.downforceRearN = std::max(0.0, q * clR);
  out.totalDownforceN = out.downforceFrontN + out.downforceRearN;
  return out;
}

double ComputeDamperForce(double v, double bumpSlow, double bumpFast, double rebSlow, double rebFast, double knee) {
  const double av = std::abs(v);
  if (v >= 0.0) {
    return (av <= knee) ? v * bumpSlow : knee * bumpSlow + (av - knee) * bumpFast;
  }
  return (av <= knee) ? v * rebSlow : -(knee * rebSlow + (av - knee) * rebFast);
}

void EvaluateAxleSuspension(
    bool isFront, const CarSpec& spec, const GarageSetup& setup,
    double lComp, double lVel, bool lContact,
    double rComp, double rVel, bool rContact,
    CornerSuspensionResult& outL, CornerSuspensionResult& outR) {
  const double kSpring = isFront ? setup.frontSpringNPerM : setup.rearSpringNPerM;
  const double kArb = isFront ? setup.frontArbNPerM : setup.rearArbNPerM;
  const double bS = isFront ? setup.frontBumpSlow : setup.rearBumpSlow;
  const double bF = isFront ? setup.frontBumpFast : setup.rearBumpFast;
  const double rS = isFront ? setup.frontReboundSlow : setup.rearReboundSlow;
  const double rF = isFront ? setup.frontReboundFast : setup.rearReboundFast;
  const double staticCamberRad = (isFront ? setup.frontCamberDeg : setup.rearCamberDeg) * kDegToRad;
  const double camberGain = isFront ? spec.frontCamberGainRadPerM : spec.rearCamberGainRadPerM;

  const double arbL = (lComp - rComp) * kArb;
  const double arbR = -arbL;

  auto evalCorner = [&](double comp, double vel, bool inContact, double arb, double sideSign, CornerSuspensionResult& out) {
    out.compressionM = comp;
    out.velocityMs = vel;
    const double totalNegCamber = staticCamberRad - comp * camberGain;
    out.camberRad = sideSign * totalNegCamber;
    if (!inContact || comp <= 0.0) {
      out.normalForceN = 0.0;
      return;
    }
    double springF = comp * kSpring;
    const double bumpStart = spec.suspMaxCompressionM * 0.82;
    if (comp > bumpStart) {
      const double pen = comp - bumpStart;
      springF += pen * spec.bumpStopStiffnessNPerM + pen * pen * spec.bumpStopStiffnessNPerM * 25.0;
    }
    const double dampF = ComputeDamperForce(vel, bS, bF, rS, rF, setup.damperKneeSpeedMs);
    out.normalForceN = Clamp(springF + dampF + arb, 0.0, 65000.0);
  };

  evalCorner(lComp, lVel, lContact, arbL, -1.0, outL);
  evalCorner(rComp, rVel, rContact, arbR, +1.0, outR);
}

double MagicFormula(double x, double B, double C, double D, double E) {
  const double bx = B * x;
  return D * std::sin(C * std::atan(bx - E * (bx - std::atan(bx))));
}

void UpdateTireTemp(TireThermalState& th, const PacejkaParams& p, double fricW, double speedMs, double ambC, double rhoRatio, double dt) {
  const double heatInSurf = fricW * 0.42;
  const double flexCore = speedMs * 4.5;
  const double cond = 42.0 * (th.surfaceTempC - th.coreTempC);
  const double hConv = (12.0 + 1.35 * speedMs) * (0.4 + 0.6 * rhoRatio);
  const double coolSurf = hConv * (th.surfaceTempC - ambC);
  const double coolCore = (5.0 + 0.35 * speedMs) * rhoRatio * (th.coreTempC - ambC);
  th.surfaceTempC = Clamp(th.surfaceTempC + ((heatInSurf - cond - coolSurf) / p.surfaceHeatCapacity) * dt, ambC - 5.0, 180.0);
  th.coreTempC = Clamp(th.coreTempC + ((flexCore + cond - coolCore) / p.coreHeatCapacity) * dt, ambC - 5.0, 150.0);
}

TireForceOutput EvaluateTire(
    const PacejkaParams& p, TireThermalState& th, double fzN,
    double vLong, double vLat, double wheelOmega, double radius,
    double camberRad, double surfMu, double coldPsi, double ambC, double rhoRatio, double dt) {
  TireForceOutput out{};
  const double hotPsi = coldPsi * ((th.coreTempC + 273.15) / 293.15);
  const double deltaT = th.surfaceTempC - p.optimalTempC;
  double thGrip = 1.0;
  if (deltaT < 0.0) {
    const double norm = std::abs(deltaT) / (p.optimalTempHalfWidthC * 2.2);
    thGrip = Clamp(1.0 - 0.22 * (1.0 - std::exp(-norm * norm * 1.4)), 0.74, 1.0);
  } else {
    const double norm = deltaT / (p.optimalTempHalfWidthC * 1.6);
    thGrip = Clamp(1.0 - 0.26 * (1.0 - std::exp(-norm * norm * 1.8)), 0.70, 1.0);
  }
  const double pDiff = (hotPsi - p.optimalPressurePsi) / 10.0;
  const double pGrip = Clamp(1.0 - 0.06 * pDiff * pDiff, 0.85, 1.0);
  const double gripFactor = thGrip * pGrip * surfMu;

  out.gripFactor = gripFactor;
  out.hotPressurePsi = hotPsi;
  if (fzN <= 1.0) {
    const double decay = std::exp(-dt * 12.0);
    th.relaxedSlipRatio *= decay;
    th.relaxedSlipAngle *= decay;
    UpdateTireTemp(th, p, 0.0, std::abs(vLong), ambC, rhoRatio, dt);
    return out;
  }

  const double vWheel = wheelOmega * radius;
  const double vAbsLong = std::abs(vLong);
  const double vRef = std::max(vAbsLong, 1.5);
  const double rawKappa = Clamp((vWheel - vLong) / vRef, -1.5, 1.5);
  const double rawAlpha = std::atan2(-vLat, std::max(vAbsLong, 0.8));

  const double vChar = std::max(vAbsLong, 2.0);
  const double aLong = Clamp(dt / (p.relaxationLengthLong / vChar + dt), 0.02, 1.0);
  const double aLat = Clamp(dt / (p.relaxationLengthLat / vChar + dt), 0.02, 1.0);
  const double spdScale = Clamp(std::hypot(vLong, vLat) / 0.35 + std::abs(vWheel) / 0.35, 0.0, 1.0);
  th.relaxedSlipRatio += (rawKappa * spdScale - th.relaxedSlipRatio) * aLong;
  th.relaxedSlipAngle += (rawAlpha * spdScale - th.relaxedSlipAngle) * aLat;

  const double kappa = th.relaxedSlipRatio;
  const double alpha = th.relaxedSlipAngle;
  const double dfz = (fzN - p.fzNominal) / p.fzNominal;
  const double loadFactor = Clamp(1.0 - p.loadSensitivity * dfz, 0.65, 1.22);
  const double Dx = p.muPeakLong * loadFactor * gripFactor * fzN;
  const double Dy = p.muPeakLat * loadFactor * gripFactor * fzN;

  const double alphaEff = alpha + camberRad * p.camberStiffness;
  const double fxPure = MagicFormula(kappa, p.Bx, p.Cx, Dx, p.Ex);
  const double fyPure = MagicFormula(alphaEff, p.By, p.Cy, Dy, p.Ey);

  const double sxNorm = kappa / 0.11;
  const double syNorm = alphaEff / 0.14;
  const double sComb = std::hypot(sxNorm, syNorm);
  double fxN = fxPure;
  double fyN = fyPure;
  if (sComb > 1e-4) {
    const double wx = std::abs(sxNorm) / sComb;
    const double wy = std::abs(syNorm) / sComb;
    const double ellip = std::hypot(fxPure / std::max(Dx, 1.0), fyPure / std::max(Dy, 1.0));
    if (ellip > 1.0) {
      fxN = fxPure / ellip;
      fyN = fyPure / ellip;
    } else if (sComb > 0.6) {
      const double gX = std::cos(0.45 * std::atan(0.7 * syNorm));
      const double gY = std::cos(0.45 * std::atan(0.7 * sxNorm));
      fxN = fxPure * (wx + (1.0 - wx) * gX);
      fyN = fyPure * (wy + (1.0 - wy) * gY);
    }
  }

  const double trailDecay = std::cos(std::min(kPi * 0.52, std::abs(alpha) * 6.2));
  const double pTrail = p.pneumaticTrailMax * std::max(-0.15, trailDecay);
  const double mzNm = -fyN * pTrail;

  const double fricW = std::abs(fxN) * std::abs(vWheel - vLong) + std::abs(fyN) * std::abs(vLat);
  UpdateTireTemp(th, p, fricW, std::hypot(vLong, vLat), ambC, rhoRatio, dt);

  out.fxN = fxN;
  out.fyN = fyN;
  out.mzNm = mzNm;
  out.slipRatio = kappa;
  out.slipAngleRad = alpha;
  return out;
}

BrakeEvalResult EvaluateCornerBrake(
    BrakeCornerState& st, const CarSpec& spec, bool isFront,
    double brakeIn, double biasFront, double handbrakeIn, double absScale,
    double wheelOmega, double speedMs, double ambC, double rhoRatio, double dt) {
  double eff = 1.0;
  if (st.rotorTempC < spec.brakeOptimalTempMinC) {
    const double t = Clamp((st.rotorTempC - 20.0) / std::max(1.0, spec.brakeOptimalTempMinC - 20.0), 0.0, 1.0);
    eff = 0.84 + 0.16 * t;
  } else if (st.rotorTempC > spec.brakeFadeStartTempC) {
    const double ft = Clamp((st.rotorTempC - spec.brakeFadeStartTempC) / std::max(1.0, spec.brakeFadeFullTempC - spec.brakeFadeStartTempC), 0.0, 1.0);
    eff = 1.0 - 0.65 * (ft * ft * (3.0 - 2.0 * ft));
  }
  st.fadeFactor = Clamp(1.0 - eff, 0.0, 1.0);

  const double biasScale = isFront ? biasFront / 0.60 : (1.0 - biasFront) / 0.40;
  const double maxT = isFront ? spec.maxBrakeTorqueFrontNm : spec.maxBrakeTorqueRearNm;
  double torqueNm = brakeIn * maxT * biasScale * eff * absScale;
  if (!isFront && handbrakeIn > 0.0) {
    torqueNm = std::max(torqueNm, handbrakeIn * spec.handbrakeTorqueRearNm * eff);
  }

  const double brakeW = torqueNm * std::abs(wheelOmega) * 0.90;
  const double dT = std::max(0.0, st.rotorTempC - ambC);
  const double convW = (4.0 + 1.15 * std::pow(std::max(speedMs, 0.5), 0.8)) * rhoRatio * dT;
  const double tK = st.rotorTempC + 273.15;
  const double aK = ambC + 273.15;
  const double radW = 5.67e-8 * 0.65 * 0.14 * (tK * tK * tK * tK - aK * aK * aK * aK);
  const double cap = spec.brakeRotorMassKg * 0.52 * kIronSpecificHeat;
  st.rotorTempC = Clamp(st.rotorTempC + ((brakeW - convW - radW) / cap) * dt, ambC, 1150.0);
  return {torqueNm, st.fadeFactor};
}

double SampleTorqueCurve(const CarSpec& spec, double rpm) {
  if (spec.torqueCurve.empty()) return 300.0;
  if (rpm <= spec.torqueCurve.front().first) return spec.torqueCurve.front().second;
  if (rpm >= spec.torqueCurve.back().first) return spec.torqueCurve.back().second;
  for (size_t i = 0; i + 1 < spec.torqueCurve.size(); ++i) {
    const auto [r0, t0] = spec.torqueCurve[i];
    const auto [r1, t1] = spec.torqueCurve[i + 1];
    if (rpm >= r0 && rpm <= r1) {
      return t0 + (t1 - t0) * ((rpm - r0) / (r1 - r0));
    }
  }
  return spec.torqueCurve.back().second;
}

double GetGearRatio(const CarSpec& spec, int gear) {
  if (gear == 0 || spec.gearRatios.empty()) return 0.0;
  if (gear == -1) return -spec.reverseRatio;
  const int idx = std::clamp(gear - 1, 0, static_cast<int>(spec.gearRatios.size()) - 1);
  return spec.gearRatios[static_cast<size_t>(idx)];
}

std::array<bool, 4> GetDrivenMask(const CarSpec& spec) {
  if (spec.drivetrain == DrivetrainLayout::AWD) return {true, true, true, true};
  if (spec.drivetrain == DrivetrainLayout::FWD) return {true, true, false, false};
  return {false, false, true, true};
}

void ApplyAxleLsd(double axleT, double wL, double wR, const GarageSetup& setup, std::array<double, 4>& out, int iL, int iR) {
  const double lock = axleT >= 0.0 ? setup.lsdPowerLock : setup.lsdCoastLock;
  const double maxLock = setup.lsdPreloadNm + std::abs(axleT) * 0.5 * lock;
  const double bias = Clamp((wL - wR) * 45.0, -maxLock, maxLock);
  out[iL] = 0.5 * axleT - bias;
  out[iR] = 0.5 * axleT + bias;
}

ElectronicsOutput EvaluateElectronics(
    int absLevel, int tcLevel, double speedMs, double brakeIn, double throtIn,
    const std::array<double, 4>& slips, const std::array<bool, 4>& driven) {
  ElectronicsOutput out;
  if (absLevel > 0 && brakeIn > 0.05 && speedMs > 2.5) {
    const double thr = -(0.16 - absLevel * 0.01);
    for (int i = 0; i < 4; ++i) {
      if (slips[i] < thr) {
        const double ex = (thr - slips[i]) / 0.08;
        out.absScale[i] = Clamp(1.0 - ex * (0.65 + absLevel * 0.03), 0.08, 1.0);
        out.absActive = true;
      }
    }
  }
  if (tcLevel > 0 && throtIn > 0.05 && speedMs > 1.5) {
    const double thr = 0.17 - tcLevel * 0.012;
    double maxSlip = 0.0;
    for (int i = 0; i < 4; ++i) {
      if (driven[i] && slips[i] > maxSlip) maxSlip = slips[i];
    }
    if (maxSlip > thr) {
      const double ex = (maxSlip - thr) / 0.09;
      out.tcThrottleScale = Clamp(1.0 - ex * (0.60 + tcLevel * 0.04), 0.15, 1.0);
      out.tcActive = true;
    }
  }
  return out;
}

PowertrainOutput StepPowertrain(
    PowertrainState& st, const CarSpec& spec, const GarageSetup& setup,
    double throtIn, double brakeIn, double clutchIn,
    bool shiftUp, bool shiftDown, bool hasDirect, int directGear,
    double tcScale, double altPwr, const std::array<double, 4>& wOmegas, double fwdSpeed, double dt) {
  PowertrainOutput out;
  const int maxGear = static_cast<int>(spec.gearRatios.size());

  if (hasDirect) {
    const int target = std::clamp(directGear, -1, maxGear);
    if (target != st.gear) {
      st.gear = target;
      st.shiftTimerS = 0.0;
    }
  } else {
    const bool upEdge = shiftUp && !st.lastShiftUp;
    const bool dnEdge = shiftDown && !st.lastShiftDown;
    const double avgDriven = (spec.drivetrain == DrivetrainLayout::FWD)
                                 ? 0.5 * (wOmegas[0] + wOmegas[1])
                                 : 0.5 * (wOmegas[2] + wOmegas[3]);

    if (upEdge && st.shiftTimerS <= 0.0 && st.gear < maxGear) {
      st.pendingGear = (st.gear == -1) ? 1 : st.gear + 1;
      st.shiftTimerS = spec.shiftTimeS;
    } else if (dnEdge && st.shiftTimerS <= 0.0 && st.gear > -1) {
      const int cand = (st.gear == 1 && fwdSpeed < 2.0) ? -1 : std::max(1, st.gear - 1);
      if (cand != st.gear) {
        const double candRatio = std::abs(GetGearRatio(spec, cand) * spec.finalDrive);
        const double projRpm = std::abs(avgDriven) * candRatio * kRadSToRpm;
        if (cand <= 0 || projRpm < spec.revLimiterRpm * 1.06) {
          st.pendingGear = cand;
          st.shiftTimerS = spec.shiftTimeS;
          if (setup.autoBlip && cand > 0) st.blipTimerS = spec.shiftTimeS * 0.9;
        }
      }
    } else if (setup.autoShift && st.shiftTimerS <= 0.0) {
      if (st.gear == 0 && throtIn > 0.1) {
        st.gear = 1;
      } else if (st.gear == -1 && throtIn > 0.15 && fwdSpeed > -0.5 && brakeIn < 0.1) {
        st.gear = 1;
      } else if (st.gear == 1 && brakeIn > 0.4 && throtIn < 0.05 && fwdSpeed < 0.3) {
        st.gear = -1;
      } else if (st.gear >= 1 && st.gear < maxGear && st.rpm > spec.redlineRpm * 0.975 &&
                 throtIn > 0.3 && clutchIn < 0.05 &&
                 fwdSpeed * GetGearRatio(spec, st.gear) * spec.finalDrive * kRadSToRpm >
                     spec.redlineRpm * 0.80 * spec.rearWheelRadiusM) {
        // A free-revving engine on the grid (or wheelspin) isn't an upshift.
        st.pendingGear = st.gear + 1;
        st.shiftTimerS = spec.shiftTimeS;
      } else if (st.gear > 1 && st.rpm < spec.redlineRpm * 0.44) {
        const double loRatio = std::abs(GetGearRatio(spec, st.gear - 1) * spec.finalDrive);
        if (std::abs(avgDriven) * loRatio * kRadSToRpm < spec.redlineRpm * 0.84) {
          st.pendingGear = st.gear - 1;
          st.shiftTimerS = spec.shiftTimeS;
          if (setup.autoBlip) st.blipTimerS = spec.shiftTimeS * 0.85;
        }
      }
    }
  }
  st.lastShiftUp = shiftUp;
  st.lastShiftDown = shiftDown;

  bool shifting = false;
  if (st.shiftTimerS > 0.0) {
    shifting = true;
    st.shiftTimerS -= dt;
    if (st.shiftTimerS <= 0.0) {
      st.shiftTimerS = 0.0;
      st.gear = st.pendingGear;
      shifting = false;
    }
  }

  double blip = 0.0;
  if (st.blipTimerS > 0.0) {
    st.blipTimerS = std::max(0.0, st.blipTimerS - dt);
    blip = 0.65;
  }

  if (st.rpm >= spec.revLimiterRpm) {
    st.revLimiterActive = true;
    st.revLimiterTimerS = 0.045;
  } else if (st.revLimiterTimerS > 0.0) {
    st.revLimiterTimerS -= dt;
    if (st.revLimiterTimerS <= 0.0) st.revLimiterActive = false;
  } else {
    st.revLimiterActive = false;
  }

  double effThrot = throtIn * tcScale;
  if (shifting && st.pendingGear > st.gear) effThrot = 0.0;
  else if (blip > 0.0) effThrot = std::max(effThrot, blip);
  if (st.revLimiterActive || st.fuelKg <= 0.001) effThrot = 0.0;

  const double idleDef = Clamp((spec.idleRpm - st.rpm) / 400.0, 0.0, 1.0);
  const double combThrot = Clamp(std::max(effThrot, idleDef * 0.22), 0.0, 1.0);

  const double peakNm = SampleTorqueCurve(spec, st.rpm) * altPwr;
  const double rpmNorm = Clamp((st.rpm - spec.idleRpm) / std::max(1.0, spec.redlineRpm - spec.idleRpm), 0.0, 1.1);
  const double engBrake = (1.0 - combThrot) * (18.0 + rpmNorm * spec.engineBrakingNmAtRedline);
  const double engNetNm = combThrot * peakNm - engBrake;

  const double pwrKw = std::max(0.0, combThrot * peakNm * st.rpm * kRpmToRadS) / 1000.0;
  st.fuelKg = std::max(0.0, st.fuelKg - (pwrKw * 0.25 / 3600.0) * dt);

  const double totalRatio = GetGearRatio(spec, st.gear) * spec.finalDrive;
  const double fAxleW = 0.5 * (wOmegas[0] + wOmegas[1]);
  const double rAxleW = 0.5 * (wOmegas[2] + wOmegas[3]);
  double drivenW = rAxleW;
  if (spec.drivetrain == DrivetrainLayout::FWD) drivenW = fAxleW;
  else if (spec.drivetrain == DrivetrainLayout::AWD) drivenW = spec.awdFrontTorqueSplit * fAxleW + (1.0 - spec.awdFrontTorqueSplit) * rAxleW;

  double clutchEngage = 1.0 - Clamp(clutchIn, 0.0, 1.0);
  if (st.gear == 0 || shifting) {
    clutchEngage = 0.0;
  } else if (std::abs(st.gear) == 1 && clutchIn < 0.05) {
    const double wheelRefRpm = std::abs(drivenW * totalRatio) * kRadSToRpm;
    if (wheelRefRpm < spec.idleRpm * 1.45) {
      const double lEng = Clamp((st.rpm - spec.idleRpm * 0.85) / (spec.idleRpm * 0.8), 0.2, 1.0);
      clutchEngage *= (throtIn > 0.05) ? std::max(0.45, lEng) : Clamp(wheelRefRpm / spec.idleRpm, 0.0, 0.5);
    }
  }

  const double engW = st.rpm * kRpmToRadS;
  double clutchNm = 0.0;
  if (clutchEngage > 0.0 && std::abs(totalRatio) > 0.01) {
    double peakCurve = 300.0;
    for (const auto& pt : spec.torqueCurve) peakCurve = std::max(peakCurve, pt.second);
    const double maxClutch = peakCurve * 2.1;
    clutchNm = Clamp((engW - drivenW * totalRatio) * 38.0, -maxClutch, maxClutch) * clutchEngage;
  }

  const double nextEngW = Clamp(
      engW + ((engNetNm - clutchNm) / spec.flywheelInertiaKgM2) * dt,
      spec.idleRpm * 0.65 * kRpmToRadS,
      spec.revLimiterRpm * 1.09 * kRpmToRadS);
  st.rpm = nextEngW * kRadSToRpm;

  const double eff = (spec.drivetrain == DrivetrainLayout::AWD) ? 0.87 : 0.91;
  const double totalAxleNm = clutchNm * totalRatio * eff;

  if (spec.drivetrain == DrivetrainLayout::RWD) {
    ApplyAxleLsd(totalAxleNm, wOmegas[2], wOmegas[3], setup, out.wheelDriveTorqueNm, 2, 3);
  } else if (spec.drivetrain == DrivetrainLayout::FWD) {
    ApplyAxleLsd(totalAxleNm, wOmegas[0], wOmegas[1], setup, out.wheelDriveTorqueNm, 0, 1);
  } else {
    const double centerBias = Clamp((fAxleW - rAxleW) * 65.0, -450.0, 450.0);
    ApplyAxleLsd(totalAxleNm * spec.awdFrontTorqueSplit - centerBias, wOmegas[0], wOmegas[1], setup, out.wheelDriveTorqueNm, 0, 1);
    ApplyAxleLsd(totalAxleNm * (1.0 - spec.awdFrontTorqueSplit) + centerBias, wOmegas[2], wOmegas[3], setup, out.wheelDriveTorqueNm, 2, 3);
  }

  out.rpm = st.rpm;
  out.gear = st.gear;
  out.revLimiterActive = st.revLimiterActive;
  out.effectiveThrottle = effThrot;
  return out;
}

// Coarse roof and bumper contacts, with equal overhangs about the axle midpoint.
std::array<Vec3, 8> BodyHullCorners(const CarSpec& car) {
  const double center = 0.5 * (car.rearAxleDistM - car.frontAxleDistM);
  const double w = car.widthM * 0.5, l = car.lengthM * 0.5;
  const double rw = w * 0.75, rl = l * 0.44;
  const double roof = car.heightM - car.cgHeightM;
  return {{{-rw, roof, center - rl}, {rw, roof, center - rl},
           {-rw, roof, center + rl}, {rw, roof, center + rl},
           {-w, -0.12, center - l}, {w, -0.12, center - l},
           {-w, -0.12, center + l}, {w, -0.12, center + l}}};
}

}  // namespace

VehicleSim::VehicleSim(const CarSpec& inSpec, const TrackData& inTrack)
    : VehicleSim(inSpec, inTrack, inSpec.defaultSetup) {}

VehicleSim::VehicleSim(const CarSpec& inSpec, const TrackData& inTrack, const GarageSetup& inSetup)
    : spec(inSpec), trackQuery(inTrack) {
  setup = inSetup;
  drivenMask_ = GetDrivenMask(spec);
  ResetAtS(10.0);
}

void VehicleSim::SetTrack(const TrackData& inTrack, double startS) {
  trackQuery = TrackQuery(inTrack);
  ResetAtS(startS);
}

void VehicleSim::SetCarSpec(const CarSpec& inSpec, bool keepPosition) {
  spec = inSpec;
  setup = inSpec.defaultSetup;
  drivenMask_ = GetDrivenMask(spec);
  if (!keepPosition) {
    ResetAtS(10.0);
  } else {
    powertrain.rpm = spec.idleRpm;
    powertrain.gear = 1;
    powertrain.fuelKg = setup.fuelKg;
  }
}

void VehicleSim::ApplySetup(const GarageSetup& inSetup) {
  setup = inSetup;
  powertrain.fuelKg = Clamp(setup.fuelKg, 2.0, 110.0);
}

void VehicleSim::SetWetness(double w) { wetness = Clamp(w, 0.0, 1.0); }
void VehicleSim::SetLaunchHold(bool active) { launchHold = active; }

void VehicleSim::ApplyExternalImpulse(double dvx, double dvy, double dvz, double dYawBody) {
  velWorld.x += Clamp(dvx, -12.0, 12.0);
  velWorld.y += Clamp(dvy, -2.0, 3.0);
  velWorld.z += Clamp(dvz, -12.0, 12.0);
  angVelBody.y += Clamp(dYawBody, -2.5, 2.5);
}

void VehicleSim::ResetAtS(double s, double initialSpeedMs, double tireTempC) {
  ResetPose(s, initialSpeedMs, tireTempC, false);
}

void VehicleSim::ResetPose(double s, double initialSpeedMs, double tireTempC, bool preserveTiming) {
  const double startS = Clamp(s, 2.0, std::max(2.0, trackQuery.track.lengthM - 10.0));
  const SampledSplinePoint sp = trackQuery.SampleAtS(startS);

  const double totalMass = spec.dryMassKg + setup.fuelKg;
  const double wb = spec.frontAxleDistM + spec.rearAxleDistM;
  const double fLoad = totalMass * kGravity * (spec.rearAxleDistM / wb) * 0.5;
  const double rLoad = totalMass * kGravity * (spec.frontAxleDistM / wb) * 0.5;
  const double scF = Clamp(fLoad / setup.frontSpringNPerM, 0.01, spec.suspMaxCompressionM * 0.75);
  const double scR = Clamp(rLoad / setup.rearSpringNPerM, 0.01, spec.suspMaxCompressionM * 0.75);
  // Match the spring mounts in Step so release doesn't eject the held car.
  const double cgAbove = spec.cgHeightM + 0.45 * spec.suspRestLengthM -
      ((scF + setup.frontRideHeightOffsetM) * spec.rearAxleDistM +
       (scR + setup.rearRideHeightOffsetM) * spec.frontAxleDistM) / wb;

  Vec3 fwd = Normalize({sp.tx, sp.ty, sp.tz});
  Vec3 up = Normalize({sp.ux, sp.uy, sp.uz});
  Vec3 right = Normalize(Cross(fwd, up));
  up = Normalize(Cross(right, fwd));
  quat = QuatFromBasis(right, up, fwd);

  const int totalLanes = DecodeLaneCount(sp.flags);
  const bool oneWay = IsOneWaySegment(sp.flags);
  double spawnLat = 0.0;
  if (!oneWay && totalLanes >= 2 && sp.halfWidthM < 25.0) {
    const double laneW = (sp.halfWidthM * 2.0) / static_cast<double>(totalLanes);
    spawnLat = (trackQuery.track.driveOnRight ? 1.0 : -1.0) * (laneW * 0.5);
  }
  // Station is the horizontal projection of the CG. Raising the car along
  // a sloped normal would move it away from startS.
  const Vec3 horizontalRight = Normalize({-fwd.z, 0.0, fwd.x});
  const double bankY = spawnLat * std::sin(sp.bankingRad);
  pos = {sp.x + horizontalRight.x * spawnLat,
         sp.y + bankY + cgAbove / std::max(0.25, up.y),
         sp.z + horizontalRight.z * spawnLat};
  velWorld = fwd * initialSpeedMs;
  angVelBody = {0.0, 0.0, 0.0};

  for (int i = 0; i < 4; ++i) {
    const double r = (i < 2) ? spec.frontWheelRadiusM : spec.rearWheelRadiusM;
    wheelOmegas[i] = initialSpeedMs / r;
    wheelSpinAngles[i] = 0.0;
    prevSuspComp[i] = (i < 2) ? scF : scR;
    wheelHintS[i] = startS;
    wheelCompVel_[i] = 0.0;
    tireThermals[i] = {tireTempC, tireTempC - 3.0, 0.0, 0.0};
    brakeStates[i] = {110.0, 0.0};
  }

  powertrain = PowertrainState{};
  const double drivenRadius = spec.drivetrain == DrivetrainLayout::FWD ? spec.frontWheelRadiusM : spec.rearWheelRadiusM;
  const double shaftRpm = initialSpeedMs / drivenRadius * spec.finalDrive * kRadSToRpm;
  while (powertrain.gear < static_cast<int>(spec.gearRatios.size()) &&
         shaftRpm * GetGearRatio(spec, powertrain.gear) > spec.redlineRpm * 0.95) {
    ++powertrain.gear;
  }
  powertrain.pendingGear = powertrain.gear;
  powertrain.rpm = Clamp(shaftRpm * GetGearRatio(spec, powertrain.gear), spec.idleRpm, spec.revLimiterRpm);
  powertrain.fuelKg = setup.fuelKg;

  carS = startS;
  carLateralOffsetM = spawnLat;
  if (!preserveTiming) {
    runTimeS = 0.0;
    runStarted = initialSpeedMs > 1.0;
    finished = false;
    sectorIndex = 0;
    sectorTimesS.clear();
    sectorTimesS.reserve(trackQuery.track.sectorSplitsM.size());
  }
  atmo_ = ComputeAtmosphere(trackQuery.track.baseAltitudeM + pos.y);
  aeroOut_ = {};
  elecOut_ = {};
  tireOut_ = {};
  suspOut_ = {};
  contacts_ = {};
  wheelWorldPos_ = {};
  wheelInContact_ = {};
  wheelSteerAngles_ = {};
  filtLatG_ = 0.0;
  filtLongG_ = 0.0;
  filtVertG_ = 1.0;
  lastFfbTorqueNm_ = 0.0;
  lastOffTrack_ = false;
  upsideDownTimerS_ = 0.0;
  lastUpsideDown_ = false;
}

void VehicleSim::RightVehicleInPlace() {
  const double savedFuel = powertrain.fuelKg;
  const double avgT = 0.25 * (tireThermals[0].surfaceTempC + tireThermals[1].surfaceTempC +
                              tireThermals[2].surfaceTempC + tireThermals[3].surfaceTempC);
  ResetPose(carS, 0.0, avgT, true);
  powertrain.fuelKg = savedFuel;
}

VehicleStateSnapshot VehicleSim::CaptureSnapshot() const {
  return static_cast<const VehicleStateSnapshot&>(*this);
}

void VehicleSim::RestoreSnapshot(const VehicleStateSnapshot& snap) {
  static_cast<VehicleStateSnapshot&>(*this) = snap;
}

void VehicleSim::Step(const DriverInput& input, double dt) {
  if (!(dt > 0.0) || !std::isfinite(dt)) return;
  // A grid lock is a pose constraint, not a brake pedal. At zero speed the
  // tire slip model cannot supply the static friction needed on grades.
  if (launchHold) {
    velWorld = {};
    angVelBody = {};
    wheelOmegas.fill(0.0);
  }
  const double totalMass = spec.dryMassKg + powertrain.fuelKg;

  const Vec3 bodyRight = RotateVec(quat, {1, 0, 0});
  const Vec3 bodyUp = RotateVec(quat, {0, 1, 0});
  const Vec3 bodyFwd = RotateVec(quat, {0, 0, -1});
  const Vec3 velBody = InvRotateVec(quat, velWorld);
  const Vec3 angVelWorld = RotateVec(quat, angVelBody);
  const double fwdSpeed = -velBody.z;
  const double speedMs = velWorld.Length();

  const double altM = trackQuery.track.baseAltitudeM + pos.y;
  atmo_ = ComputeAtmosphere(altM);
  const double altPwr = ComputeAltitudePowerFactor(atmo_.densityRatio, spec.aspiration);

  const double hTrackF = spec.frontTrackM * 0.5;
  const double hTrackR = spec.rearTrackM * 0.5;
  const double mYF = -spec.cgHeightM + spec.frontWheelRadiusM + spec.suspRestLengthM * 0.55 + setup.frontRideHeightOffsetM;
  const double mYR = -spec.cgHeightM + spec.rearWheelRadiusM + spec.suspRestLengthM * 0.55 + setup.rearRideHeightOffsetM;
  const std::array<Vec3, 4> localMounts{{
      {-hTrackF, mYF, -spec.frontAxleDistM},
      {+hTrackF, mYF, -spec.frontAxleDistM},
      {-hTrackR, mYR, +spec.rearAxleDistM},
      {+hTrackR, mYR, +spec.rearAxleDistM},
  }};

  const double steerCenter = Clamp(input.steer, -1.0, 1.0) * spec.maxSteerWheelRad;
  const double fToe = setup.frontToeDeg * kDegToRad;
  const double rToe = setup.rearToeDeg * kDegToRad;
  const double wb = spec.frontAxleDistM + spec.rearAxleDistM;
  double steerFL = steerCenter, steerFR = steerCenter;
  if (std::abs(steerCenter) > 1e-4) {
    const double turnR = wb / std::tan(std::abs(steerCenter));
    const double inner = std::atan(wb / std::max(1.5, turnR - hTrackF));
    const double outer = std::atan(wb / (turnR + hTrackF));
    if (steerCenter > 0.0) {
      steerFR = steerCenter + (inner - steerCenter) * spec.ackermannFactor;
      steerFL = steerCenter + (outer - steerCenter) * spec.ackermannFactor;
    } else {
      steerFL = steerCenter - (inner - std::abs(steerCenter)) * spec.ackermannFactor;
      steerFR = steerCenter - (outer - std::abs(steerCenter)) * spec.ackermannFactor;
    }
  }
  wheelSteerAngles_ = {steerFL + fToe, steerFR - fToe, +rToe, -rToe};

  bool anyOff = false;
  double barrierPenMax = 0.0, barrierNX = 0.0, barrierNZ = 0.0;
  for (int i = 0; i < 4; ++i) {
    const Vec3 mountW = pos + RotateVec(quat, localMounts[i]);
    contacts_[i] = trackQuery.QueryContact(mountW.x, mountW.z, wheelHintS[i]);
    wheelHintS[i] = contacts_[i].s;
    if (static_cast<int>(contacts_[i].surfaceType) >= static_cast<int>(SurfaceType::Gravel)) anyOff = true;
    if (contacts_[i].barrierPenetrationM > barrierPenMax) {
      barrierPenMax = contacts_[i].barrierPenetrationM;
      barrierNX = contacts_[i].barrierNormalX;
      barrierNZ = contacts_[i].barrierNormalZ;
    }

    const double radius = (i < 2) ? spec.frontWheelRadiusM : spec.rearWheelRadiusM;
    const double upDot = Dot(bodyUp, contacts_[i].normal);
    if (upDot > 0.25) {
      const double distToRoad = (mountW.y - contacts_[i].groundY) * contacts_[i].normal.y / upDot;
      const double maxRay = spec.suspRestLengthM + spec.suspMaxDroopM + radius;
      if (distToRoad < maxRay) {
        const double comp = Clamp(spec.suspRestLengthM + radius - distToRoad, 0.0, spec.suspMaxCompressionM);
        wheelInContact_[i] = comp > 0.0;
        const double rawVel = (comp - prevSuspComp[i]) / dt;
        wheelCompVel_[i] += (rawVel - wheelCompVel_[i]) * std::min(1.0, dt * 65.0);
        prevSuspComp[i] = comp;
      } else {
        wheelInContact_[i] = false;
        wheelCompVel_[i] += (0.0 - wheelCompVel_[i]) * std::min(1.0, dt * 40.0);
        prevSuspComp[i] = 0.0;
      }
    } else {
      wheelInContact_[i] = false;
      wheelCompVel_[i] += (0.0 - wheelCompVel_[i]) * std::min(1.0, dt * 40.0);
      prevSuspComp[i] = 0.0;
    }

    const double ext = spec.suspRestLengthM - prevSuspComp[i];
    wheelWorldPos_[i] = mountW - bodyUp * ext;
  }
  lastOffTrack_ = anyOff;

  EvaluateAxleSuspension(true, spec, setup, prevSuspComp[0], wheelCompVel_[0], wheelInContact_[0],
                         prevSuspComp[1], wheelCompVel_[1], wheelInContact_[1], suspOut_[0], suspOut_[1]);
  EvaluateAxleSuspension(false, spec, setup, prevSuspComp[2], wheelCompVel_[2], wheelInContact_[2],
                         prevSuspComp[3], wheelCompVel_[3], wheelInContact_[3], suspOut_[2], suspOut_[3]);

  const std::array<double, 4> slips{
      tireThermals[0].relaxedSlipRatio, tireThermals[1].relaxedSlipRatio,
      tireThermals[2].relaxedSlipRatio, tireThermals[3].relaxedSlipRatio,
  };
  elecOut_ = EvaluateElectronics(setup.absLevel, setup.tcLevel, speedMs, input.brake, input.throttle, slips, drivenMask_);

  const bool holdGrid = launchHold;
  const auto drive = StepPowertrain(
      powertrain, spec, setup,
      Clamp(input.throttle, 0.0, 1.0),
      holdGrid ? 0.0 : Clamp(input.brake, 0.0, 1.0),
      holdGrid ? 1.0 : Clamp(input.clutch, 0.0, 1.0),
      holdGrid ? false : input.shiftUp,
      holdGrid ? false : input.shiftDown,
      holdGrid ? true : input.hasDirectGear,
      holdGrid ? 1 : input.directGear,
      elecOut_.tcThrottleScale, altPwr, wheelOmegas, fwdSpeed, dt);
  if (holdGrid) {
    powertrain.gear = 1;
    powertrain.shiftTimerS = 0.0;
    powertrain.pendingGear = 1;
  }

  Vec3 forceW{0.0, -totalMass * kGravity, 0.0};
  Vec3 torqueW{0.0, 0.0, 0.0};

  const double pitchRad = std::asin(Clamp(bodyFwd.y, -1.0, 1.0));
  aeroOut_ = EvaluateAero(spec, setup, fwdSpeed, atmo_.densityKgM3, pitchRad);
  if (speedMs > 0.2) {
    forceW = forceW - velWorld * (aeroOut_.dragN / speedMs);
  }
  const double avgUpDot = 0.25 * (Dot(bodyUp, contacts_[0].normal) + Dot(bodyUp, contacts_[1].normal) +
                                  Dot(bodyUp, contacts_[2].normal) + Dot(bodyUp, contacts_[3].normal));
  const double aeroScale = Clamp((avgUpDot - 0.25) / 0.5, 0.0, 1.0);
  forceW = forceW - bodyUp * (aeroOut_.totalDownforceN * aeroScale);
  const double aeroPitchNm = (aeroOut_.downforceRearN * spec.rearAxleDistM - aeroOut_.downforceFrontN * spec.frontAxleDistM) * aeroScale;
  torqueW = torqueW + bodyRight * aeroPitchNm;

  double totalFrontSteerMz = 0.0;
  const double wetGripScale = 1.0 - 0.26 * wetness;
  // Estimated thin-film rolling penalty, ~0.005 at 100 km/h in full rain.
  // Bound it at high speed: this is not a deep standing water model.
  const double waterDrag = wetness * std::min(0.017, 0.002 + 0.000004 * speedMs * speedMs);
  const double effAmbC = atmo_.tempC - 4.0 * wetness;

  for (int i = 0; i < 4; ++i) {
    const bool isFront = i < 2;
    const double radius = isFront ? spec.frontWheelRadiusM : spec.rearWheelRadiusM;
    const auto& contact = contacts_[i];
    const auto& susp = suspOut_[i];
    const auto& tParams = isFront ? spec.frontTire : spec.rearTire;
    const double delta = wheelSteerAngles_[i];

    Vec3 wFwd = RotateVec(quat, {std::sin(delta), 0.0, -std::cos(delta)});
    wFwd = Normalize(wFwd - contact.normal * Dot(wFwd, contact.normal));
    Vec3 wRight = Normalize(Cross(wFwd, contact.normal));

    const Vec3 rArm = wheelWorldPos_[i] - pos - contact.normal * radius;
    const Vec3 cpVel = velWorld + Cross(angVelWorld, rArm);
    const double vLong = Dot(cpVel, wFwd);
    const double vLat = Dot(cpVel, wRight);

    tireOut_[i] = EvaluateTire(
        tParams, tireThermals[i], susp.normalForceN, vLong, vLat, wheelOmegas[i], radius,
        susp.camberRad, contact.gripMultiplier * wetGripScale, setup.tirePressurePsi[i],
        effAmbC, atmo_.densityRatio, dt);

    const BrakeEvalResult brk = EvaluateCornerBrake(
        brakeStates[i], spec, isFront,
        holdGrid ? 1.0 : Clamp(input.brake, 0.0, 1.0),
        setup.brakeBiasFront,
        holdGrid ? 1.0 : Clamp(input.handbrake, 0.0, 1.0),
        holdGrid ? 1.0 : elecOut_.absScale[i],
        wheelOmegas[i], speedMs, effAmbC, atmo_.densityRatio, dt);

    const double rollDragN = susp.normalForceN * (contact.rollingResistance + waterDrag);
    const double rollTorque = rollDragN * radius * std::tanh(wheelOmegas[i] * 2.0);
    const double nextW = wheelOmegas[i] + ((drive.wheelDriveTorqueNm[i] - tireOut_[i].fxN * radius - rollTorque) / spec.wheelInertiaKgM2) * dt;
    const double brkDW = (brk.torqueNm / spec.wheelInertiaKgM2) * dt;
    if (holdGrid || std::abs(nextW) <= brkDW) {
      wheelOmegas[i] = 0.0;
    } else {
      wheelOmegas[i] = nextW - (nextW >= 0.0 ? 1.0 : -1.0) * brkDW;
    }
    wheelSpinAngles[i] += wheelOmegas[i] * dt;

    if (susp.normalForceN > 0.0) {
      forceW = forceW + contact.normal * susp.normalForceN;
      // Rolling resistance already acts on the wheel, hence on tire slip.
      // Applying it again to the chassis would double the energy loss.
      const Vec3 cForce = wFwd * tireOut_[i].fxN + wRight * tireOut_[i].fyN;
      forceW = forceW + cForce;

      torqueW = torqueW + Cross(wheelWorldPos_[i] - pos, contact.normal * susp.normalForceN);
      const double rcH = isFront ? spec.frontRollCenterHeightM : spec.rearRollCenterHeightM;
      torqueW = torqueW + Cross(rArm + bodyUp * rcH, cForce);
      torqueW = torqueW - contact.normal * tireOut_[i].mzNm;

      if (isFront) {
        totalFrontSteerMz += tireOut_[i].mzNm - tireOut_[i].fyN * 0.022;
      }
    }
  }

  simTimeS += dt;
  if (holdGrid) return;  // Rev, cool and update contacts; freeze pose and race clock.

  if (barrierPenMax > 0.0) {
    const double vInto = -(velWorld.x * barrierNX + velWorld.z * barrierNZ);
    const double wallF = barrierPenMax * 95000.0 + std::max(0.0, vInto) * 8500.0;
    forceW.x += barrierNX * wallF - velWorld.x * 1800.0;
    forceW.z += barrierNZ * wallF - velWorld.z * 1800.0;
    angVelBody.z *= 0.96;
    angVelBody.x *= 0.98;
  }

  const double meanRoadY = 0.25 * (contacts_[0].groundY + contacts_[1].groundY + contacts_[2].groundY + contacts_[3].groundY);
  if (avgUpDot < 0.78 || pos.y - meanRoadY < 0.45) {
    for (const Vec3& corner : BodyHullCorners(spec)) {
      const Vec3 rArm = RotateVec(quat, corner);
      const Vec3 hp = pos + rArm;
      const TrackContactResult hc = trackQuery.QueryContact(hp.x, hp.z, carS);
      const double pen = hc.groundY - hp.y;
      if (pen > 0.0) {
        const Vec3 vp = velWorld + Cross(angVelWorld, rArm);
        const double vn = Dot(vp, hc.normal);
        const double fN = Clamp(pen * 95000.0 - vn * 9500.0, 0.0, 120000.0);
        if (fN > 0.0) {
          const Vec3 vt = vp - hc.normal * vn;
          const double vtSpd = vt.Length();
          const double fFric = vtSpd > 0.05 ? fN * 0.58 * std::tanh(vtSpd * 3.0) / vtSpd : 0.0;
          const Vec3 cf = hc.normal * fN - vt * fFric;
          forceW = forceW + cf;
          torqueW = torqueW + Cross(rArm, cf);
        }
      }
    }
    if (avgUpDot < 0.25) {
      angVelBody = angVelBody * 0.992;
    }
  }

  const double invMass = 1.0 / totalMass;
  const Vec3 aWorld = forceW * invMass;
  velWorld = velWorld + aWorld * dt;
  pos = pos + velWorld * dt;

  const Vec3 torqueB = InvRotateVec(quat, torqueW);
  const double Ix = spec.inertia.x, Iy = spec.inertia.y, Iz = spec.inertia.z;
  const double wx = angVelBody.x, wy = angVelBody.y, wz = angVelBody.z;
  const double damp = 35.0 + speedMs * 2.5;
  angVelBody.x += ((torqueB.x - (Iz - Iy) * wy * wz - wx * damp) / Ix) * dt;
  angVelBody.y += ((torqueB.y - (Ix - Iz) * wz * wx - wy * damp * 0.4) / Iy) * dt;
  angVelBody.z += ((torqueB.z - (Iy - Ix) * wx * wy - wz * damp) / Iz) * dt;
  quat = IntegrateWorldOmega(quat, RotateVec(quat, angVelBody), dt);

  const Vec3 properBody = InvRotateVec(quat, {aWorld.x, aWorld.y + kGravity, aWorld.z});
  filtLatG_ += (properBody.x / kGravity - filtLatG_) * 0.03;
  filtLongG_ += (-properBody.z / kGravity - filtLongG_) * 0.03;
  filtVertG_ += (properBody.y / kGravity - filtVertG_) * 0.03;
  lastFfbTorqueNm_ = totalFrontSteerMz / 14.0;

  // Use the integrated CG. Axle averaging biases asymmetric cars, lags by a
  // tick, and can never reach an open endpoint until both axles cross it.
  const auto center = trackQuery.QueryContact(pos.x, pos.z, carS);
  carS = center.s;
  carLateralOffsetM = center.lateralOffsetM;

  lastUpsideDown_ = avgUpDot < 0.25;
  if (lastUpsideDown_) {
    upsideDownTimerS_ += dt;
    if ((speedMs < 3.5 && upsideDownTimerS_ > 1.6) || upsideDownTimerS_ > 4.0) {
      RightVehicleInPlace();
    }
  } else {
    upsideDownTimerS_ = 0.0;
  }

  if (!runStarted && speedMs > 1.5) runStarted = true;
  if (runStarted && !finished) {
    runTimeS += dt;
    const auto& splits = trackQuery.track.sectorSplitsM;
    while (sectorIndex < static_cast<int>(splits.size()) && carS >= splits[sectorIndex]) {
      sectorTimesS.push_back(runTimeS);
      ++sectorIndex;
    }
    finished = carS >= trackQuery.FinishS();
  }
}

TelemetryFrame VehicleSim::GetTelemetryFrame(const DriverInput& input, bool includeSectors) const {
  TelemetryFrame f;
  const double spd = velWorld.Length();
  f.simTimeS = simTimeS;
  f.pos = pos;
  f.quat = quat;
  f.velWorld = velWorld;
  f.angVelBody = angVelBody;
  f.speedMs = spd;
  f.speedKmh = spd * 3.6;
  f.rpm = powertrain.rpm;
  f.gear = powertrain.gear;
  f.throttle = Clamp(input.throttle, 0.0, 1.0);
  f.brake = Clamp(input.brake, 0.0, 1.0);
  f.clutch = Clamp(input.clutch, 0.0, 1.0);
  f.steer = Clamp(input.steer, -1.0, 1.0);
  f.latG = filtLatG_;
  f.longG = filtLongG_;
  f.vertG = filtVertG_;
  f.ffbTorqueNm = lastFfbTorqueNm_;
  f.ffbNormalized = lastFfbTorqueNm_ / 14.0;
  f.altitudeM = atmo_.altitudeM;
  f.airDensityKgM3 = atmo_.densityKgM3;
  f.airDensityPct = atmo_.densityRatio * 100.0;
  f.ambientTempC = atmo_.tempC;
  f.enginePowerFactor = ComputeAltitudePowerFactor(atmo_.densityRatio, spec.aspiration);
  f.trackS = carS;
  f.trackProgress = finished ? 1.0 : Clamp(carS / std::max(1.0, trackQuery.FinishS()), 0.0, 1.0);
  f.lateralOffsetM = carLateralOffsetM;
  f.runTimeS = runTimeS;
  f.sectorIndex = sectorIndex;
  if (includeSectors) f.sectorTimesS = sectorTimesS;
  f.finished = finished;
  f.offTrack = lastOffTrack_;
  f.isUpsideDown = lastUpsideDown_;
  f.absActive = elecOut_.absActive;
  f.tcActive = elecOut_.tcActive;
  f.revLimiterActive = powertrain.revLimiterActive;
  f.fuelKg = powertrain.fuelKg;
  f.downforceN = aeroOut_.totalDownforceN;
  f.dragN = aeroOut_.dragN;
  f.segmentFlags = contacts_[0].flags | contacts_[2].flags;
  f.wetness = wetness;

  for (int i = 0; i < 4; ++i) {
    auto& w = f.wheels[i];
    w.slipAngleDeg = tireOut_[i].slipAngleRad * kRadToDeg;
    w.slipRatio = tireOut_[i].slipRatio;
    w.loadN = suspOut_[i].normalForceN;
    w.fxN = tireOut_[i].fxN;
    w.fyN = tireOut_[i].fyN;
    w.mzNm = tireOut_[i].mzNm;
    w.angularVelRadS = wheelOmegas[i];
    w.surfaceTempC = tireThermals[i].surfaceTempC;
    w.coreTempC = tireThermals[i].coreTempC;
    w.pressurePsi = tireOut_[i].hotPressurePsi;
    w.gripFactor = tireOut_[i].gripFactor;
    w.brakeTempC = brakeStates[i].rotorTempC;
    w.brakeFade = brakeStates[i].fadeFactor;
    w.suspCompressionM = suspOut_[i].compressionM;
    w.suspVelocityMs = suspOut_[i].velocityMs;
    w.camberDeg = suspOut_[i].camberRad * kRadToDeg;
    w.surfaceType = contacts_[i].surfaceType;
    w.inContact = wheelInContact_[i];
    w.steerAngleRad = wheelSteerAngles_[i];
    w.worldPos = wheelWorldPos_[i];
    w.spinAngleRad = wheelSpinAngles[i];
  }
  return f;
}

}  // namespace ApexEarth
