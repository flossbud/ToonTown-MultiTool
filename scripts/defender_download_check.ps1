# Check Windows builds the way a browser's download is checked.
#
# After a download, Chrome and Edge hand the file to Windows' attachment
# services (IAttachmentExecute::Save with the source address): the zone mark
# and the antivirus scan of a downloaded file. That scan is the only one that
# flagged a build's zip (Defender "Trojan:Script/Wacatac.B!ml", a cloud
# machine-learning verdict): an on-demand scan and a copy marked as
# downloaded both said clean. So every Windows build goes through the same
# call before it is handed to anyone.
#
# What is checked is what people download: each zip as GitHub serves it
# (-Zips, fetched from the artifact's /zip address; its exact bytes), and each
# exe bare (-Bare). A zip made here from the same exe is not the same test:
# the flagged build's exe, zipped here, passed. Each file is handed to
# IAttachmentExecute::Save where it is, with a github.com source address. Per
# file: the HRESULT, whether the file is still there, and the name of any
# Defender detection that names it; a file flagged is removed by Defender.
#
# The proof that the check can fail: EICAR's test file (made here, never
# stored as a file in the repository), zipped and bare, through the same
# call. If neither comes back flagged by the call, Defender on this machine
# is not really scanning and the summary says "NOT A VALID CHECK ON THIS
# RUNNER".
#
# A machine remembers a verdict: once a file was flagged there, any read of
# it is refused, so a second check of the same file on the same machine
# shows nothing new.
#
# -Probe prints Defender's state (Get-MpComputerStatus, Get-MpPreference).
# -SwitchOn turns on, for this machine, what the check needs (real-time
# monitoring, the download scan, cloud lookups, archive scanning) and takes
# away the path exclusions (GitHub's runner excludes C:\ and D:\), prints the
# state again, and puts every setting it changed back before it exits: for a
# CI runner only. Sample submission is left as it is (sending a build to
# Microsoft is not this check's business).
#
# Exit code: 0 all files clean and the check valid; 1 a file flagged or not
# there; 2 the check is not valid here; 3 a usage error.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\defender_download_check.ps1 `
#     -Zips "served\windows-installer.zip;served\windows-updater.zip" `
#     -Bare "dist\Setup.exe;dist\Updater.exe" -Out result.txt `
#     [-Probe] [-SwitchOn] [-Source https://github.com/...] [-NoEicar]
param(
    [string]$Zips = "",
    [string]$Bare = "",
    [string]$Out = "",
    [string]$Source = "",
    [string]$Work = "",
    [switch]$Probe,
    [switch]$SwitchOn,
    [switch]$NoEicar
)

$ErrorActionPreference = "Continue"
# Lists are one argument each, separated by ";" (powershell -File passes
# every argument as one string).
function Split-List([string]$v) { return @($v -split ";" | ForEach-Object { $_.Trim() } | Where-Object { $_ }) }
$ZipList = Split-List $Zips
$BareList = Split-List $Bare
$lines = New-Object System.Collections.Generic.List[string]
# Lines go to the console and the summary, never to a function's output
# (in PowerShell that would become the function's return value).
function Say([string]$text) {
    [Console]::Out.WriteLine($text)
    $lines.Add($text) | Out-Null
}

if (-not $Source) {
    $repo = if ($env:GITHUB_REPOSITORY) { $env:GITHUB_REPOSITORY } else { "owner/repo" }
    $run = if ($env:GITHUB_RUN_ID) { $env:GITHUB_RUN_ID } else { "1" }
    $Source = "https://github.com/$repo/actions/runs/$run"
}
if (-not $Work) { $Work = Join-Path ([System.IO.Path]::GetTempPath()) ("dlcheck-" + [guid]::NewGuid().ToString("N").Substring(0, 8)) }
New-Item -ItemType Directory -Force $Work | Out-Null

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
Add-Type -TypeDefinition @"
using System; using System.Runtime.InteropServices;
[ComImport, Guid("73db1241-1e85-4581-8e4f-a81e1d0f8c57"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IAttachmentExecuteDl {
  [PreserveSig] int SetClientTitle([MarshalAs(UnmanagedType.LPWStr)] string t);
  [PreserveSig] int SetClientGuid(ref Guid g);
  [PreserveSig] int SetLocalPath([MarshalAs(UnmanagedType.LPWStr)] string p);
  [PreserveSig] int SetFileName([MarshalAs(UnmanagedType.LPWStr)] string p);
  [PreserveSig] int SetSource([MarshalAs(UnmanagedType.LPWStr)] string p);
  [PreserveSig] int SetReferrer([MarshalAs(UnmanagedType.LPWStr)] string p);
  [PreserveSig] int CheckPolicy();
  [PreserveSig] int Prompt(IntPtr hwnd, int prompt, out int action);
  [PreserveSig] int Save();
}
[ComImport, Guid("4125dd96-e03a-4103-8f70-e0597d803b9c")] public class AttachmentServicesDl {}
public static class DownloadScan {
  // The client id a browser would pass; any fixed GUID keeps the prompt
  // settings separate from other clients.
  public static int[] Save(string path, string source) {
    var a = (IAttachmentExecuteDl) new AttachmentServicesDl();
    var g = new Guid("2676a9a2-d919-4fee-9187-152100393ab2");
    a.SetClientGuid(ref g);
    int h1 = a.SetLocalPath(path);
    int h2 = a.SetSource(source);
    int h3 = a.Save();
    Marshal.ReleaseComObject(a);
    return new int[] { h1, h2, h3 };
  }
}
"@

function Hex([int]$h) { return ("0x{0:X8}" -f $h) }

function Show-Defender([string]$when) {
    Say "== Defender, $when"
    try {
        $s = Get-MpComputerStatus -ErrorAction Stop
        foreach ($k in "AMServiceEnabled", "AntivirusEnabled", "RealTimeProtectionEnabled",
                       "IoavProtectionEnabled", "OnAccessProtectionEnabled",
                       "BehaviorMonitorEnabled", "IsTamperProtected", "AMRunningMode",
                       "AntivirusSignatureVersion", "AntivirusSignatureLastUpdated",
                       "AntivirusSignatureAge", "AMProductVersion", "AMEngineVersion") {
            Say ("  {0}: {1}" -f $k, $s.$k)
        }
    } catch { Say "  Get-MpComputerStatus failed: $($_.Exception.Message)" }
    try {
        $p = Get-MpPreference -ErrorAction Stop
        foreach ($k in "DisableRealtimeMonitoring", "DisableIOAVProtection", "MAPSReporting",
                       "SubmitSamplesConsent", "CloudBlockLevel", "CloudExtendedTimeout",
                       "DisableBlockAtFirstSeen", "DisableArchiveScanning") {
            Say ("  {0}: {1}" -f $k, $p.$k)
        }
        foreach ($k in "ExclusionPath", "ExclusionExtension", "ExclusionProcess") {
            $v = $p.$k
            Say ("  {0}: {1}" -f $k, $(if ($v) { ($v -join "; ") } else { "(none)" }))
        }
    } catch { Say "  Get-MpPreference failed: $($_.Exception.Message)" }
}

$script:wasSet = [ordered]@{}        # what Switch-On changed, for Switch-Back
$script:wasExcluded = @()

function Switch-On {
    Say "== Switching on what the check needs (this machine only)"
    $want = [ordered]@{
        DisableRealtimeMonitoring = $false
        DisableIOAVProtection     = $false
        DisableBlockAtFirstSeen   = $false
        DisableArchiveScanning    = $false      # the served builds are zips
        MAPSReporting             = 2          # Advanced: cloud lookups
    }
    $before = $null
    try { $before = Get-MpPreference -ErrorAction Stop } catch { }
    foreach ($k in $want.Keys) {
        try {
            $arg = @{ $k = $want[$k]; ErrorAction = "Stop" }
            Set-MpPreference @arg
            if ($before -and $before.$k -ne $want[$k]) { $script:wasSet[$k] = $before.$k }
            Say "  $k -> $($want[$k]): done"
        } catch { Say "  $k -> $($want[$k]): FAILED $($_.Exception.Message)" }
    }
    # A path excluded from scanning is never scanned, the call included.
    $paths = @($(if ($before) { $before.ExclusionPath }) | Where-Object { $_ })
    if ($paths.Count) {
        try {
            Remove-MpPreference -ExclusionPath $paths -ErrorAction Stop
            $script:wasExcluded = $paths
            Say "  ExclusionPath $($paths -join '; ') -> removed"
        } catch { Say "  ExclusionPath $($paths -join '; ') -> FAILED $($_.Exception.Message)" }
    }
    # A Defender that was switched off may need its service to pick it up.
    Start-Sleep -Seconds 5
    try { Update-MpSignature -ErrorAction Stop; Say "  signatures updated" }
    catch { Say "  Update-MpSignature: $($_.Exception.Message)" }
}

function Switch-Back {
    if (-not ($script:wasSet.Count -or $script:wasExcluded.Count)) { return }
    Say "== Putting the settings back"
    foreach ($k in $script:wasSet.Keys) {
        try {
            $arg = @{ $k = $script:wasSet[$k]; ErrorAction = "Stop" }
            Set-MpPreference @arg
            Say "  $k -> $($script:wasSet[$k]): back"
        } catch { Say "  $k -> $($script:wasSet[$k]): FAILED $($_.Exception.Message)" }
    }
    if ($script:wasExcluded.Count) {
        try {
            Add-MpPreference -ExclusionPath $script:wasExcluded -ErrorAction Stop
            Say "  ExclusionPath $($script:wasExcluded -join '; '): back"
        } catch { Say "  ExclusionPath: FAILED $($_.Exception.Message)" }
    }
}

function Detections-For([string]$path, [datetime]$since) {
    $leaf = Split-Path $path -Leaf
    $names = @()
    try {
        $dets = Get-MpThreatDetection -ErrorAction Stop | Where-Object {
            $_.InitialDetectionTime -ge $since.AddSeconds(-2) -and
            (($_.Resources -join " ") -like "*$leaf*") }
        foreach ($d in $dets) {
            $t = Get-MpThreat -ThreatID $d.ThreatID -ErrorAction SilentlyContinue
            $names += $(if ($t) { $t.ThreatName } else { "ThreatID $($d.ThreatID)" })
        }
    } catch { }
    return ($names | Select-Object -Unique)
}

# One file through the call, where it is. Returns "flagged", "clean" or
# "not there" (removed on write by the real-time scan, or never there: the
# line says which detection, if any, names it).
function Check-One([string]$path, [string]$label) {
    $since = Get-Date
    Start-Sleep -Milliseconds 300
    if (-not (Test-Path -LiteralPath $path)) {
        $names = @(Detections-For $path $since.AddMinutes(-10))
        Say ("  {0}: not there before the call; detection: {1}" -f $label,
             $(if ($names.Count) { $names -join ", " } else { "none (never there?)" }))
        return "not there"
    }
    try {
        $sha = (Get-FileHash -LiteralPath $path -Algorithm SHA256 -ErrorAction Stop).Hash.Substring(0, 16).ToLower() + "..."
    } catch {
        # The real-time scan may refuse reads of a file it has caught; the
        # call is made all the same.
        $sha = "unreadable (" + $_.Exception.Message.Trim() + ")"
    }
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    $h = [DownloadScan]::Save($path, $Source)
    $ms = $clock.ElapsedMilliseconds
    Start-Sleep -Seconds 2
    $after = Test-Path -LiteralPath $path
    $names = @(Detections-For $path $since)
    $flagged = ($h[2] -ne 0) -or (-not $after) -or ($names.Count -gt 0)
    Say ("  {0}: sha256 {1}; SetLocalPath={2} SetSource={3} Save={4} ({8} ms); still there: {5}; detection: {6} => {7}" -f
         $label, $sha, (Hex $h[0]), (Hex $h[1]), (Hex $h[2]), $after,
         $(if ($names.Count) { $names -join ", " } else { "none" }),
         $(if ($flagged) { "FLAGGED" } else { "clean" }), $ms)
    return $(if ($flagged) { "flagged" } else { "clean" })
}

Say "Download check (IAttachmentExecute::Save, as a browser after a download)"
Say "  source address: $Source"
Say "  machine: $([System.Environment]::OSVersion.VersionString)"
if ($Probe -or $SwitchOn) { Show-Defender "as found" }
if ($SwitchOn) { Switch-On; Show-Defender "after switching on" }

if (-not $ZipList.Count -and -not $BareList.Count) {
    Say "usage: give -Zips and/or -Bare (each a list separated by ';')"
    Switch-Back
    exit 3
}

$results = [ordered]@{}

# The proof first: the check must be able to fail here.
$valid = $true
if (-not $NoEicar) {
    Say "== The proof: EICAR's test file through the same call"
    # EICAR's standard test string (eicar.org), each character's code plus
    # one: made here, so that no file in the repository holds it.
    $codes = @(
        89, 54, 80, 34, 81, 38, 65, 66, 81, 92, 53, 93, 81, 91, 89, 54, 53,
        41, 81, 95, 42, 56, 68, 68, 42, 56, 126, 37, 70, 74, 68, 66, 83, 46,
        84, 85, 66, 79, 69, 66, 83, 69, 46, 66, 79, 85, 74, 87, 74, 83, 86,
        84, 46, 85, 70, 84, 85, 46, 71, 74, 77, 70, 34, 37, 73, 44, 73, 43)
    $e = -join ($codes | ForEach-Object { [char]($_ - 1) })
    $eDir = Join-Path $Work "eicar"
    New-Item -ItemType Directory -Force $eDir | Out-Null
    # Zipped first: the bytes on disk are not the test string, so a scan on
    # write does not take it before the call.
    $eZip = Join-Path $eDir "eicar-test.zip"
    $z = [System.IO.Compression.ZipFile]::Open($eZip, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        $entry = $z.CreateEntry("eicar-test.com", [System.IO.Compression.CompressionLevel]::Optimal)
        $w = New-Object System.IO.StreamWriter($entry.Open(), (New-Object System.Text.ASCIIEncoding))
        $w.Write($e); $w.Dispose()
    } finally { $z.Dispose() }
    $rz = Check-One $eZip "eicar-test.zip (zipped here)"
    $eBare = Join-Path $eDir "eicar-test.com"
    try { [System.IO.File]::WriteAllText($eBare, $e, (New-Object System.Text.ASCIIEncoding)) }
    catch { Say "  writing eicar-test.com failed: $($_.Exception.Message)" }
    $rb = Check-One $eBare "eicar-test.com (bare)"
    $byCall = @($rz, $rb) -contains "flagged"
    if (-not $byCall) {
        $valid = $false
        Say "  EICAR was not flagged by the call: the download scan is not shown to work here"
    } else {
        Say "  EICAR was flagged by the call: the check can fail here"
    }
    foreach ($f in $eZip, $eBare) { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue }
}

Say "== The builds"
foreach ($zp in $ZipList) {
    # A zip as GitHub serves it to anyone who downloads the artifact (fetched
    # from the artifact's /zip address): its exact bytes. A zip made here
    # from the same exe is not the same test: the flagged build's exe,
    # zipped here, passed the call that its served zip failed.
    $label = "$(Split-Path $zp -Leaf) (as GitHub serves it)"
    $results[$label] = Check-One $zp $label
}
foreach ($bp in $BareList) {
    $label = "$(Split-Path $bp -Leaf) (bare)"
    $results[$label] = Check-One $bp $label
}

Say "== Summary"
$flagged = @($results.Keys | Where-Object { $results[$_] -ne "clean" })
foreach ($k in $results.Keys) { Say ("  {0}: {1}" -f $k, $results[$k]) }
if (-not $valid) {
    Say "NOT A VALID CHECK ON THIS RUNNER"
} elseif ($flagged.Count) {
    Say ("FLAGGED: {0} (do not hand this build out)" -f ($flagged -join ", "))
} else {
    Say "ALL CLEAN (the check flagged EICAR, so it can fail here)"
}

Remove-Item -LiteralPath $Work -Recurse -Force -ErrorAction SilentlyContinue
Switch-Back
if ($Out) {
    New-Item -ItemType Directory -Force (Split-Path $Out) -ErrorAction SilentlyContinue | Out-Null
    $lines | Set-Content -LiteralPath $Out -Encoding UTF8
}
if (-not $valid) { exit 2 }
if ($flagged.Count) { exit 1 }
exit 0
