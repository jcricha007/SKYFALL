using UnrealBuildTool;
public class SkyfallDummyEditorTarget : TargetRules {
    public SkyfallDummyEditorTarget(TargetInfo Target) : base(Target) {
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.V6;
        IncludeOrderVersion = EngineIncludeOrderVersion.Unreal5_7;
        CppStandard = CppStandardVersion.Cpp20;
        ExtraModuleNames.Add("SkyfallDummy");
    }
}
