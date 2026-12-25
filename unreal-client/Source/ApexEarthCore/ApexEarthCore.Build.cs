using UnrealBuildTool;

public class ApexEarthCore : ModuleRules
{
    public ApexEarthCore(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        CppStandard = CppStandardVersion.Cpp20;
        bEnableExceptions = false;

        PublicDependencyModuleNames.AddRange(new string[]
        {
            "Core"
        });
    }
}
