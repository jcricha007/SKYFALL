using UnrealBuildTool;
public class SkyfallDummy : ModuleRules {
    public SkyfallDummy(ReadOnlyTargetRules Target) : base(Target) {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new string[] {"Core","CoreUObject","Engine","InputCore","Sockets","Networking","ProceduralMeshComponent"});
    }
}
