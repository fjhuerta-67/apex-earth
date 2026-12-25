#pragma once

#include "ApexTypes.h"
#include <string_view>

namespace ApexEarth {
// Colors are packed sRGB 0xRRGGBB. The game owns conversion to scene linear.
struct CarEntry {
  CarSpec spec;
  std::vector<uint32_t> paints;
};

APEXEARTHCORE_API std::vector<CarEntry> FactoryGarage();
// Data, never code: one versioned UTF-8 manifest per vehicle. Invalid data leaves garage untouched.
APEXEARTHCORE_API bool AddCarPack(std::string_view text, std::vector<CarEntry> &garage, std::string &error);
} // namespace ApexEarth
