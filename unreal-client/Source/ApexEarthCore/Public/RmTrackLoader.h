#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "ApexTypes.h"

namespace ApexEarth {

struct Vec3f {
  float x = 0.0f;
  float y = 0.0f;
  float z = 0.0f;
};

struct Vec2f {
  float x = 0.0f;
  float y = 0.0f;
};

struct ProceduralMeshData {
  std::vector<Vec3f> vertices;  // Unreal Engine 5 centimeters: +X East, +Y South, +Z Up
  std::vector<Vec3f> normals;
  std::vector<Vec2f> uvs;
  std::vector<uint32_t> indices;  // Clockwise front-face in left-handed UE5!
};

struct LoadedTerrainData {
  std::vector<Vec3f> verticesCm;
  std::vector<Vec3f> normals;
  std::vector<Vec3f> colors;
  std::vector<uint32_t> indices;
};

struct LoadedTrackPackage {
  TrackData track;
  LoadedTerrainData terrain;
  ProceduralMeshData roadMeshCm;  // UV = (lateral meters, spline meters) / 4.
  ProceduralMeshData curbMeshCm;
  ProceduralMeshData guardrailMeshCm;
  ProceduralMeshData tunnelInnerMeshCm;
  ProceduralMeshData bridgeParapetMeshCm;
  // Legacy single-section preview; use all cutoutsCm to clip a route.
  std::vector<Vec3f> cesiumCutoutPolygonCm;
  int dominantLanes = 2;
  int tunnelSpanCount = 0;
  int bridgeSampleCount = 0;
  ProceduralMeshData whiteLinesCm;
  ProceduralMeshData yellowLinesCm;
  // Simple, implicitly closed rings in UE centimeters. Bridges are not carved.
  std::vector<std::vector<Vec3f>> cutoutsCm;

  // Once the component sections own their copies, retain only the road data
  // and clipping rings needed for driving, car swaps and live scenery toggles.
  void ReleaseMeshStaging() {
    terrain = {};
    roadMeshCm = {};
    curbMeshCm = {};
    guardrailMeshCm = {};
    whiteLinesCm = {};
    yellowLinesCm = {};
    tunnelInnerMeshCm = {};
    bridgeParapetMeshCm = {};
  }
};

/**
 * Pure C++20 coordinate converter from .rmtrack ENU meters (+X East, +Y Up, +Z South)
 * to Unreal Engine 5 + Cesium for Unreal left-handed centimeters (+X East, +Y South, +Z Up).
 */
inline Vec3f EnuMetersToUeCm(double enuX, double enuY, double enuZ) {
  return {
      static_cast<float>(enuX * 100.0),
      static_cast<float>(enuZ * 100.0),
      static_cast<float>(enuY * 100.0),
  };
}

inline Vec3f EnuDirToUeDir(double enuX, double enuY, double enuZ) {
  return {
      static_cast<float>(enuX),
      static_cast<float>(enuZ),
      static_cast<float>(enuY),
  };
}

/**
 * Loads a UTF-8 directory path containing meta.json, spline.bin and optional terrain.bin.
 * On failure, outPkg is empty and outError identifies the invalid file.
 */
APEXEARTHCORE_API bool LoadRmTrackFromDirectory(const std::string& trackDirPath, LoadedTrackPackage& outPkg,
                                                std::string& outError);

/** Read the route ID and name without allocating a scenery DOM in the picker. */
APEXEARTHCORE_API bool ReadStageSummary(const std::string& directory, std::string& id, std::string& name);

/** Rebuilds road meshes and Cesium clipping rings from in-memory track samples. */
APEXEARTHCORE_API void BuildUe5RoadMeshes(LoadedTrackPackage& pkg);

}  // namespace ApexEarth
