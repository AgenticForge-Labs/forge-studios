using UnrealBuildTool;
using System.Collections.Generic;
public class ForgeAnimationTarget : TargetRules {
    public ForgeAnimationTarget(TargetInfo Target) : base(Target) {
        Type = TargetType.Game;
        DefaultBuildSettings = BuildSettingsVersion.V2;
        ExtraModuleNames.Add("ForgeAnimation");
    }
}
