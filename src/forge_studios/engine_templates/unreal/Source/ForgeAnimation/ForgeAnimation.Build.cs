using UnrealBuildTool;
public class ForgeAnimation : ModuleRules {
    public ForgeAnimation(ReadOnlyTargetRules Target) : base(Target) {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine", "Json", "ImageWrapper", "RenderCore" });
    }
}
