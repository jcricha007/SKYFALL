using UnrealBuildTool;
public class SkyfallDummyEditorTarget : TargetRules {
    public SkyfallDummyEditorTarget(TargetInfo Target) : base(Target) {
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.Latest;
        IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
        CppStandard = CppStandardVersion.Cpp20;
        ExtraModuleNames.Add("SkyfallDummy");
    }
}
