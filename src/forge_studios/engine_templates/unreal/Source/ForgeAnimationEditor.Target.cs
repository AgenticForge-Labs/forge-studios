using UnrealBuildTool;
using System.Collections.Generic;
public class ForgeAnimationEditorTarget : TargetRules {
    public ForgeAnimationEditorTarget(TargetInfo Target) : base(Target) {
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.V2;
        ExtraModuleNames.Add("ForgeAnimation");
    }
}
