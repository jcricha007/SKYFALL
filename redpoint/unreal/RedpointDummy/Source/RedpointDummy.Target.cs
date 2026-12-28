using UnrealBuildTool;
public class RedpointDummyTarget : TargetRules {
    public RedpointDummyTarget(TargetInfo Target) : base(Target) {
        Type = TargetType.Game;
        DefaultBuildSettings = BuildSettingsVersion.V6;
        IncludeOrderVersion = EngineIncludeOrderVersion.Unreal5_7;
        CppStandard = CppStandardVersion.Cpp20;
        ExtraModuleNames.Add("RedpointDummy");
    }
}
