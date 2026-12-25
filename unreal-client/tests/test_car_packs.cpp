#include "ApexCarPack.h"
#include "ApexVehicleSim.h"
#include "../Source/ApexEarth/Private/ApexAudioModel.h"
#include <fstream>
#include <iostream>
#include <iterator>
#include <cassert>

int main() {
  using namespace ApexEarth;
  auto garage = FactoryGarage();
  assert(garage.size() == 4);
  std::ifstream file("Examples/club_coupe.car");
  std::string pack{std::istreambuf_iterator<char>(file), {}};
  std::string error;
  if (!AddCarPack(pack, garage, error)) {
    std::cerr << error << '\n';
    return 1;
  }
  assert(garage.size() == 5 && garage.back().paints.at(1) == 0xe03524);
  const auto &c = garage.back().spec;
  assert(c.visualId == "bmw_2002_turbo" && c.gearRatios.size() == 5 && c.torqueCurve.at(3).second == 250);
  VehicleSim sim(c, CreateFlatTestTrack());
  DriverInput gas{};
  gas.throttle = 1;
  for (int i = 0; i < 5000; ++i)
    sim.Step(gas);
  assert(sim.velWorld.Length() > 12 && sim.carS > 30);
  assert(!AddCarPack(pack, garage, error));
  const std::string base = "version=1\r\nname=Test\r\nid=test\r\nbase=mini_r58_jcw\r\n";
  for (auto invalid :
       {"dryMassKg=nan", "gears=4", "gears=2,3,1", "torqueNm=900:30,500:60", "id=a", "redlineRpm=21000",
        "colors=#xyz123", "unrecognized=7", "frontAxleDistM=-2", "dryMassKg=900junk"}) {
    assert(!AddCarPack(base + invalid, garage, error) && !error.empty());
  }
  assert(!AddCarPack("version=1\nname=x\nid=../bad\nbase=mini_r58_jcw", garage, error));
  assert(!AddCarPack(base + "cylinders=3.5", garage, error));
  assert(garage.size() == 5);
  assert(AddCarPack(base + "cylinders=8\nenginePosition=rear\naspiration=NA", garage, error));
  auto sound = VehicleAudio::Describe(garage.back().spec);
  assert(sound.cylinders == 8 && sound.rearEngine && !sound.turbo);
  std::cout << "Car pack overrides, palette, test drive and validation passed\n";
}
