# Run the full pipeline: download -> clips -> Postiz.
#
# Examples:
#   .\scripts\run_pipeline.ps1 -Url "https://www.youtube.com/watch?v=..." -Platform tiktok,youtube -PostType draft -Vertical
#   .\scripts\run_pipeline.ps1 -Url "https://www.youtube.com/watch?v=..." -Platform tiktok -MaxClips 3 -DryRun

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Url,

    [string[]]$Platform = @(),

    [ValidateSet("draft", "schedule", "now")]
    [string]$PostType = "draft",

    [switch]$Vertical,

    [int]$MaxClips = 5,

    [string]$Start,

    [string]$Hashtags,

    [string]$SettingsFile,

    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root

try {
    $cliArgs = @(
        "-m", "clipper", "run", $Url,
        "--max-clips", $MaxClips,
        "--post-type", $PostType
    )

    foreach ($name in $Platform) {
        $cliArgs += @("--platform", $name)
    }
    if ($Vertical) { $cliArgs += "--vertical" }
    if ($PSBoundParameters.ContainsKey("Start") -and $Start) {
        $cliArgs += @("--start", $Start)
    }
    if ($PSBoundParameters.ContainsKey("Hashtags") -and $null -ne $Hashtags) {
        $cliArgs += @("--hashtags", $Hashtags)
    }
    if ($SettingsFile) {
        $cliArgs += @("--settings-file", $SettingsFile)
    }
    if ($DryRun) { $cliArgs += "--dry-run" }

    & python @cliArgs
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
