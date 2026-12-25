#pragma once

#include "CoreMinimal.h"

class AActor;
class FJsonObject;

// Game thread. Owner supplies the track-local origin and owns all generated components.
void BuildApexScenery(AActor* Owner, const TSharedPtr<FJsonObject>& Meta);

// Game thread on weather changes only. 0 day, 1 dusk, 2 night, 3 wet.
void UpdateApexScenery(AActor* Owner, int32 Mode);
