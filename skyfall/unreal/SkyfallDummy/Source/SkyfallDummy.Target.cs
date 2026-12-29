using UnrealBuildTool;
public class SkyfallDummyTarget : TargetRules {
    public SkyfallDummyTarget(TargetInfo Target) : base(Target) {
        Type = TargetType.Game;
        DefaultBuildSettings = BuildSettingsVersion.Latest;
        IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
        CppStandard = CppStandardVersion.Cpp20;
        ExtraModuleNames.Add("SkyfallDummy");
    }
}
