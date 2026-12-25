using UnrealBuildTool;
using System.Collections.Generic;

public class ApexEarthTarget : TargetRules
{
    public ApexEarthTarget(TargetInfo Target) : base(Target)
    {
        Type = TargetType.Game;
        DefaultBuildSettings = BuildSettingsVersion.V5;
        IncludeOrderVersion = EngineIncludeOrderVersion.Unreal5_5;
        CppStandard = CppStandardVersion.Cpp20;
        ExtraModuleNames.AddRange(new string[] { "ApexEarthCore", "ApexEarth" });
    }
}
