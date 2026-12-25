#include "ApexCarPack.h"
#include "ApexPresets.h"

#include <charconv>
#include <map>
#include <locale>
#include <sstream>
#include <system_error>

namespace ApexEarth {
namespace {
using View = std::string_view;
View Trim(View v) {
  const auto first = v.find_first_not_of(" \r\t");
  if (first == View::npos)
    return {};
  return v.substr(first, v.find_last_not_of(" \r\t") - first + 1);
}
View Take(View &v, char delimiter) {
  const auto split = v.find(delimiter);
  View field = Trim(v.substr(0, split));
  v = split == View::npos ? View{} : v.substr(split + 1);
  return field;
}
bool Number(View v, double &dst, double low, double high) {
  if (v.empty())
    return false;
  double x = 0;
  // UE's bundled libc++ on some platforms lacks floating-point from_chars.
  std::istringstream input{std::string(v)};
  input.imbue(std::locale::classic());
  if (!(input >> x) || !input.eof() || !std::isfinite(x) || x < low || x > high)
    return false;
  dst = x;
  return true;
}
struct Field {
  View key;
  double &value;
  double low, high;
};
} // namespace

std::vector<CarEntry> FactoryGarage() {
  // Artist palettes, not a claim of matching OEM paint codes.
  std::vector<CarEntry> cars;
  for (const auto &id : GetHeroCarIds()) {
    const uint32_t signature = id == "mini_r58_jcw"     ? 0xbe1426
                               : id == "porsche_959"    ? 0xabb4bf
                               : id == "bmw_2002_turbo" ? 0xf3ede0
                                                        : 0x244682;
    cars.push_back({GetCarPreset(id),
                    {signature, 0x181b21, 0xe8ebed, 0x88939e, 0xc31429, 0x0a3d32, 0x194a99, 0xe89522, 0x5a294d,
                     0x467f89}});
  }
  return cars;
}

bool AddCarPack(View text, std::vector<CarEntry> &garage, std::string &error) {
  auto fail = [&](const std::string &why) {
    error = why;
    return false;
  };
  error.clear();
  if (text.empty() || text.size() > 32768 || text.find('\0') != View::npos)
    return fail("Empty, binary, or oversized pack");
  if (text.starts_with("\xEF\xBB\xBF"))
    text.remove_prefix(3);
  std::map<View, View> fields;
  while (!text.empty()) {
    View line = Take(text, '\n');
    if (line.empty() || line.front() == ';')
      continue;
    View key = Take(line, '=');
    if (key.empty() || Trim(line).empty() || !fields.emplace(key, Trim(line)).second)
      return fail("Missing value or duplicate field: " + std::string(key));
  }
  auto pop = [&](View key) -> View {
    auto it = fields.find(key);
    if (it == fields.end())
      return {};
    View v = it->second;
    fields.erase(it);
    return v;
  };
  if (pop("version") != "1")
    return fail("Expected version=1");
  const View id = pop("id"), base = pop("base"), name = pop("name");
  if (id.empty() || id.size() > 48 ||
      id.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789_") != View::npos)
    return fail("Use a lowercase ASCII car id containing only letters, digits and underscores");
  if (name.empty() || name.size() > 80 || name.find_first_of("\t\r") != View::npos)
    return fail("Missing or invalid display name");
  const auto baseIds = GetHeroCarIds();
  if (std::find(baseIds.begin(), baseIds.end(), base) == baseIds.end())
    return fail("Unknown base car");
  for (const auto &e : garage)
    if (e.spec.id == id)
      return fail("Duplicate car id");
  CarEntry entry{GetCarPreset(std::string(base)), {0x204d59, 0xf0ece4, 0xb91e25, 0x171b20}};
  auto &car = entry.spec;
  car.visualId = base;
  car.id = id;
  car.name = name;
  car.subtitle = "Community car";
  auto &setup = car.defaultSetup;
  const Field numbers[] = {{"dryMassKg", car.dryMassKg, 400, 4500},
                           {"lengthM", car.lengthM, 2.1, 7},
                           {"widthM", car.widthM, 1, 2.7},
                           {"heightM", car.heightM, 0.7, 2.7},
                           {"frontAxleDistM", car.frontAxleDistM, 0.5, 2.8},
                           {"rearAxleDistM", car.rearAxleDistM, 0.5, 2.8},
                           {"frontTrackM", car.frontTrackM, 0.9, 2.4},
                           {"rearTrackM", car.rearTrackM, 0.9, 2.4},
                           {"cgHeightM", car.cgHeightM, 0.22, 0.95},
                           {"frontWheelRadiusM", car.frontWheelRadiusM, 0.2, 0.55},
                           {"rearWheelRadiusM", car.rearWheelRadiusM, 0.2, 0.55},
                           {"inertiaPitch", car.inertia.x, 100, 10000},
                           {"inertiaYaw", car.inertia.y, 100, 10000},
                           {"inertiaRoll", car.inertia.z, 60, 5000},
                           {"idleRpm", car.idleRpm, 400, 4500},
                           {"redlineRpm", car.redlineRpm, 1800, 21000},
                           {"revLimiterRpm", car.revLimiterRpm, 1800, 22000},
                           {"finalDrive", car.finalDrive, 1, 7},
                           {"shiftTimeS", car.shiftTimeS, 0.01, 1},
                           {"awdFrontTorqueSplit", car.awdFrontTorqueSplit, 0, 1},
                           {"dragCoeffBase", car.dragCoeffBase, 0.1, 1.2},
                           {"frontalAreaM2", car.frontalAreaM2, 0.8, 5},
                           {"maxBrakeTorqueFrontNm", car.maxBrakeTorqueFrontNm, 300, 15000},
                           {"maxBrakeTorqueRearNm", car.maxBrakeTorqueRearNm, 200, 12000},
                           {"frontSpringNPerM", setup.frontSpringNPerM, 9000, 300000},
                           {"rearSpringNPerM", setup.rearSpringNPerM, 9000, 300000},
                           {"brakeBiasFront", setup.brakeBiasFront, 0.45, 0.8},
                           {"steeringLockDeg", setup.steeringLockDeg, 180, 1440},
                           {"frontLatGrip", car.frontTire.muPeakLat, 0.5, 2.5},
                           {"rearLatGrip", car.rearTire.muPeakLat, 0.5, 2.5},
                           {"frontLongGrip", car.frontTire.muPeakLong, 0.5, 2.5},
                           {"rearLongGrip", car.rearTire.muPeakLong, 0.5, 2.5}};
  for (const auto &f : numbers) {
    View v = pop(f.key);
    if (!v.empty() && !Number(v, f.value, f.low, f.high))
      return fail("Invalid " + std::string(f.key));
  }
  if (!(car.idleRpm < car.redlineRpm && car.redlineRpm <= car.revLimiterRpm) ||
      car.frontAxleDistM + car.rearAxleDistM >= car.lengthM ||
      std::max(car.frontTrackM, car.rearTrackM) > car.widthM || car.cgHeightM >= car.heightM)
    return fail("Inconsistent RPM limits or body dimensions");
  if (auto drive = pop("drive"); !drive.empty()) {
    if (drive == "FWD")
      car.drivetrain = DrivetrainLayout::FWD;
    else if (drive == "RWD")
      car.drivetrain = DrivetrainLayout::RWD;
    else if (drive == "AWD")
      car.drivetrain = DrivetrainLayout::AWD;
    else
      return fail("Expected FWD, RWD, or AWD");
  }
  if (car.drivetrain == DrivetrainLayout::AWD && !(car.awdFrontTorqueSplit > 0 && car.awdFrontTorqueSplit < 1))
    return fail("Set awdFrontTorqueSplit between 0 and 1 for AWD");
  if (auto aspiration = pop("aspiration"); !aspiration.empty()) {
    if (aspiration == "NA")
      car.aspiration = AspirationType::NA;
    else if (aspiration == "TURBO")
      car.aspiration = AspirationType::TURBO;
    else
      return fail("Expected NA or TURBO");
  }
  if (auto cylinders = pop("cylinders"); !cylinders.empty()) {
    double count = 0;
    if (!Number(cylinders, count, 1, 16) || std::trunc(count) != count)
      return fail("Expected 1 to 16 cylinders");
    car.audioCylinders = static_cast<int>(count);
  }
  if (auto placement = pop("enginePosition"); !placement.empty()) {
    if (placement == "front")
      car.audioRearEngine = 0;
    else if (placement == "rear")
      car.audioRearEngine = 1;
    else
      return fail("Expected front or rear enginePosition");
  }
  if (View ratios = pop("gears"); !ratios.empty()) {
    car.gearRatios.clear();
    if (ratios.back() == ',')
      return fail("Empty gear");
    while (!ratios.empty()) {
      double ratio = 0;
      if (car.gearRatios.size() >= 10 || !Number(Take(ratios, ','), ratio, 0.2, 6) ||
          (!car.gearRatios.empty() && ratio >= car.gearRatios.back()))
        return fail("Invalid gear progression");
      car.gearRatios.push_back(ratio);
    }
    if (car.gearRatios.size() < 2)
      return fail("At least two forward gears required");
  }
  if (View curve = pop("torqueNm"); !curve.empty()) {
    car.torqueCurve.clear();
    if (curve.back() == ',')
      return fail("Empty torque point");
    while (!curve.empty()) {
      auto pair = Take(curve, ',');
      double rpm = 0, torque = 0;
      if (car.torqueCurve.size() >= 64 || !Number(Take(pair, ':'), rpm, 0, 25000) ||
          !Number(Trim(pair), torque, 0, 3000) ||
          (!car.torqueCurve.empty() && rpm <= car.torqueCurve.back().first))
        return fail("Invalid rpm:Nm curve");
      car.torqueCurve.emplace_back(rpm, torque);
    }
    if (car.torqueCurve.size() < 2)
      return fail("At least two torque points required");
  }
  if (View colors = pop("colors"); !colors.empty()) {
    entry.paints.clear();
    if (colors.back() == ',')
      return fail("Empty color");
    while (!colors.empty()) {
      View hex = Take(colors, ',');
      if (hex.size() != 7 || hex.front() != '#' || entry.paints.size() >= 32)
        return fail("Expected up to 32 #RRGGBB colors");
      uint32_t rgb = 0;
      const auto r = std::from_chars(hex.data() + 1, hex.data() + 7, rgb, 16);
      if (r.ec != std::errc{} || r.ptr != hex.data() + 7)
        return fail("Invalid paint");
      entry.paints.push_back(rgb);
    }
  }
  if (!fields.empty())
    return fail("Unknown option: " + std::string(fields.begin()->first));
  garage.push_back(std::move(entry));
  return true;
}
} // namespace ApexEarth
