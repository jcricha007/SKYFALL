using UnrealBuildTool;
public class RedpointDummy : ModuleRules {
    public RedpointDummy(ReadOnlyTargetRules Target) : base(Target) {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new string[] {"Core","CoreUObject","Engine","InputCore","Sockets","Networking","ProceduralMeshComponent"});
    }
}
