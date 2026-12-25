using UnrealBuildTool;

public class ApexEarth : ModuleRules
{
    public ApexEarth(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        CppStandard = CppStandardVersion.Cpp20;
        bUseUnity = false; // Avoid merging renderer and HUD translation-unit color names.

        PublicDependencyModuleNames.AddRange(new string[]
        {
            "Core",
            "CoreUObject",
            "Engine",
            "InputCore",
            "EnhancedInput",
            "UMG",
            "Slate",
            "SlateCore",
            "HTTP",
            "Json",
            "JsonUtilities",
            "ProceduralMeshComponent",
            "Niagara",
            "CesiumRuntime",
            "ApexEarthCore"
        });

        PrivateDependencyModuleNames.AddRange(new string[]
        {
            "RenderCore",
            "SignalProcessing",
            "AudioExtensions",
            "RHI"
        });
    }
}
