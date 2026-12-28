# Roll Call on a real Windows desktop (CI: test-windows.yml, test-windows-rollcall).
#
# Each phase drives a private /DRollcallTestArgs=1 pair and proves the outcome with
# files, registry keys and log stamps, never with an exit code alone. Run the
# phases in this order on a clean machine:
#
#   cancel     fresh PC: Install, stopped mid-copy  -> nothing left behind
#   install    double-click, the window clicks Install -> installed, choices saved
#   fail       Repair with a forced copy failure    -> the previous version is back
#   update     the app hands over to the updater window -> updated and reopened
#   updater    the Updater exe: already current; then, on an install made to
#              look older, the app open -> Close it for me -> updated; a
#              forced failure and a cancel mid-copy -> the old version stays
#   uninstall  unins000.exe hands over to the uninstall window -> removed
#   updater-absent  the Updater on a PC without the app -> installs nothing
#
#   all-users  elevated only: repair and uninstall a machine-wide install
#   all        every phase, in order, on a disposable clean test system
#
#   pwsh scripts/rollcall_windows_check.ps1 -Phase <name> -Setup <Setup.exe> -Out <dir>
#            [-Updater <Updater.exe>]
param(
    [Parameter(Mandatory)]
    [ValidateSet('cancel', 'install', 'fail', 'update', 'updater', 'uninstall', 'updater-absent', 'all-users', 'all')]
    [string] $Phase,
    [Parameter(Mandatory)] [string] $Setup,
    [string] $Updater = '',
    [Parameter(Mandatory)] [string] $Out,
    [switch] $Beta = ($env:ROLLCALL_FLAVOR -eq 'beta')
)
$ErrorActionPreference = 'Stop'

if ($Phase -eq 'all') {
    if (-not (Test-Path -LiteralPath $Updater -PathType Leaf)) { throw 'Supply -Updater for all phases' }
    foreach ($step in 'cancel','install','fail','update','updater','uninstall','updater-absent','all-users') {
        & $PSCommandPath -Phase $step -Setup $Setup -Updater $Updater -Out $Out -Beta:$Beta
    }
    return
}

$Setup = (Resolve-Path -LiteralPath $Setup).Path
if ($Updater) { $Updater = (Resolve-Path -LiteralPath $Updater).Path }
$Out = [IO.Path]::GetFullPath($Out)
$repo = Split-Path -Parent $PSScriptRoot
$AppName, $ConfigDirName, $idName = 'ToonTown MultiTool', 'toontown_multitool', 'STABLE_APPID'
if ($Beta) { $AppName, $ConfigDirName, $idName = 'ToonTown MultiTool Beta', 'toontown_multitool_beta', 'BETA_APPID' }
$elevated = ([Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
$adminTemp = Join-Path ([Environment]::GetFolderPath('Windows')) 'Temp'
if ($elevated) {
    Write-Host "::warning title=Roll Call $Phase::Elevated automation drops window screenshots. Checking protected logs."
}
$appId = ((Get-Content (Join-Path $repo 'packaging\windows\guids.env')) |
    Where-Object { $_ -like "$idName=*" }).Split('=', 2)[1]
$uninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\${appId}_is1"
$appDir = Join-Path $env:LOCALAPPDATA "Programs\$AppName"
$appExe = Join-Path $appDir 'ToonTownMultiTool.exe'
$startMenu = Join-Path ([Environment]::GetFolderPath('Programs')) "$AppName\$AppName.lnk"
$desktop = Join-Path ([Environment]::GetFolderPath('Desktop')) "$AppName.lnk"
$settings = Join-Path $env:USERPROFILE ".config\$ConfigDirName\settings.json"
$windowLog = Join-Path $env:TEMP 'ttmt-rollcall.log'
$shots = Join-Path $Out "shots-$Phase"
New-Item -ItemType Directory -Force -Path $Out | Out-Null
if (-not $elevated) { New-Item -ItemType Directory -Force -Path $shots | Out-Null }

function Test-Switch([string] $suffix = '', [string] $extra = '') {
    $option = '--auto'
    if (-not $elevated) { $option += " --shots $shots$suffix" }
    if ($extra) { $option += " $extra" }
    return '"/RCARGS=' + $option + '"'
}

function Fail([string] $why) {
    Write-Host "::error::rollcall $Phase`: $why"
    throw "rollcall $Phase`: $why"
}

function Check([bool] $ok, [string] $what) {
    if ($ok) { Write-Host "  ok    $what" } else { Fail $what }
}

function Window-Logs {
    # The handoff phase checks for an unexpected start at either level.
    if (-not $elevated -or $Phase -eq 'update') {
        if (Test-Path $windowLog) { $windowLog }
        if (-not $elevated) { return }
    }
    # An elevated Setup and its engine can have separate protected logs.
    # Ignore planted names and links. Never follow a user-writable folder.
    $sections = [Security.AccessControl.AccessControlSections]'Owner,Access'
    $expected = [Security.AccessControl.RawSecurityDescriptor]::new(
        'O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)').GetSddlForm($sections)
    foreach ($folder in (Get-ChildItem $adminTemp -Directory -Filter 'ttmt-rollcall-log-*' |
                         Sort-Object CreationTimeUtc)) {
        if ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        try {
            $acl = Get-Acl -LiteralPath $folder.FullName
            if ($acl.GetSecurityDescriptorSddlForm($sections) -cne $expected) { continue }
            $file = Get-Item -LiteralPath (Join-Path $folder.FullName 'rollcall.log') -ErrorAction Stop
            if (-not ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { $file.FullName }
        } catch { continue }
    }
}

function Mark-Log {
    $offsets = @{}
    foreach ($file in (Window-Logs)) { $offsets[$file] = (Get-Item -LiteralPath $file).Length }
    return $offsets
}

function Log-Since($mark) {
    $text = foreach ($file in (Window-Logs)) {
        $offset = [long]$mark[$file]
        try { $bytes = [IO.File]::ReadAllBytes($file) } catch [IO.IOException] { continue }
        if ($bytes.Length -gt $offset) {
            [Text.Encoding]::UTF8.GetString($bytes, $offset, $bytes.Length - $offset)
        }
    }
    return ($text -join [Environment]::NewLine)
}

function Wait-Log($mark, [string[]] $any, [int] $seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        $text = Log-Since $mark
        foreach ($needle in $any) { if ($text.Contains($needle)) { return $text } }
        Start-Sleep -Milliseconds 500
    }
    return (Log-Since $mark)
}

function Save-Screen([string] $name) {
    # The whole desktop, for whatever a hung process is showing (a message
    # box, a window behind another). Never fails the phase.
    try {
        Add-Type -AssemblyName System.Windows.Forms, System.Drawing
        $bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
        $bitmap = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height
        $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
        $graphics.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
        $path = Join-Path $Out "$name.png"
        $bitmap.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
        $graphics.Dispose(); $bitmap.Dispose()
        Write-Host "  shot  $path"
    } catch {
        Write-Host "  (no screenshot: $($_.Exception.Message))"
    }
}

function Show-Captured([string] $capture) {
    foreach ($stream in 'out', 'err') {
        $file = Join-Path $Out "$capture.$stream"
        Write-Host "--- $capture std$stream ---"
        if (Test-Path $file) { Get-Content $file | ForEach-Object { Write-Host $_ } }
    }
    Write-Host '--- end ---'
}

function Start-And-Wait([string] $file, $arguments, [int] $seconds = 300,
                        [string] $capture = '', [string] $workdir = '') {
    # Waits for the process itself. Start-Process -Wait would also wait for
    # everything it started (the reopened app never exits).
    #
    # -capture NAME sends stdout/stderr to $Out\NAME.out/.err. A windowed
    # Python build started without them has sys.stdout = None, so anything
    # that writes to it raises, and PyInstaller shows a message box that
    # never goes away: the app's --self-check hung exactly so (CI 44838083868).
    #
    # On a timeout: a screenshot, the process tree is killed (so it cannot
    # hold files for the next phase), then the phase fails.
    $extra = @{}
    if ($capture) {
        $extra.RedirectStandardOutput = Join-Path $Out "$capture.out"
        $extra.RedirectStandardError = Join-Path $Out "$capture.err"
    }
    if ($workdir) { $extra.WorkingDirectory = $workdir }
    $p = Start-Process -FilePath $file -ArgumentList $arguments -PassThru @extra
    $null = $p.Handle          # keeps ExitCode readable after the exit
    if (-not $p.WaitForExit($seconds * 1000)) {
        $p.Refresh()
        Write-Host "  hung  pid $($p.Id), window title: '$($p.MainWindowTitle)'"
        Save-Screen "$(if ($capture) { $capture } else { 'process' })-timeout"
        try { $p.Kill($true) } catch { Write-Host "  (kill: $($_.Exception.Message))" }
        $null = $p.WaitForExit(15000)
        if ($capture) { Show-Captured $capture }
        Fail "$file did not exit within $seconds s (killed)"
    }
    if ($capture) { Show-Captured $capture }
    return $p.ExitCode
}

function Run-Setup([string[]] $arguments) {
    Write-Host "  run   $Setup $($arguments -join ' ')"
    $code = Start-And-Wait $Setup $arguments
    Write-Host "  exit  $code"
    return $code
}

function Self-Check([string] $capture) {
    # Captured like the other jobs' --self-check, so its output is in the
    # artifact and sys.stdout exists.
    $code = Start-And-Wait $appExe '--self-check' 120 $capture
    $out = Join-Path $Out "$capture.out"
    $said = (Test-Path $out) -and ((Get-Content $out -Raw) -match 'self-check OK')
    Check ($code -eq 0 -and $said) "installed app --self-check (exit $code, said OK: $said)"
}

function Run-Updater([string[]] $arguments) {
    Write-Host "  run   $Updater $($arguments -join ' ')"
    $code = Start-And-Wait $Updater $arguments
    Write-Host "  exit  $code"
    return $code
}

$brandKey = "HKCU:\Software\flossbud\$AppName"

function Make-Older {
    # The Updater carries the same build as the install CI just made: make
    # the install read as an older one (what Setup and the window compare).
    Set-ItemProperty $brandKey -Name BuildNumber -Value 1 -Type DWord
    Set-ItemProperty $brandKey -Name AppVersion -Value 'v0.0.1-ci'
    Set-ItemProperty $uninstallKey -Name DisplayVersion -Value 'v0.0.1-ci'
}

function Installed-Build {
    return [int](Get-ItemProperty $brandKey).BuildNumber
}

function App-Running {
    return [bool](Get-Process -Name ToonTownMultiTool -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -eq $appExe })
}

function Show-Glowup-Run([string] $log) {
    # The run's measured split and longest still time, for the report.
    ($log -split "`r?`n") | Where-Object { $_ -like '*glowup run:*' } |
        ForEach-Object { Write-Host "  $_" }
}

function Require-Install {
    # Later phases build on the install phase; say so plainly when it is not there.
    Check ((Test-Path $uninstallKey) -and (Test-Path $appExe)) 'installed by the install phase'
}

function Stop-Leftovers {
    # A failed phase must not leave Setup or a window running into the next
    # one. Setup and its temp copy, and every Roll Call window; never the app.
    Get-Process -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and ($_.Path -eq $Setup -or ($Updater -and $_.Path -eq $Updater) -or
                                     $_.Path -like '*\is-*.tmp\*' -or
                                     $_.Path -like '*\rollcall.exe') } |
        ForEach-Object {
            Write-Host "  stop  $($_.Id) $($_.Path)"
            Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
        }
}

function Show-Log($mark) {
    Write-Host '--- window log (this phase) ---'
    Write-Host (Log-Since $mark)
    Write-Host '--- end ---'
}

function Copy-Logs {
    if ($elevated) {
        Log-Since $phaseMark | Set-Content (Join-Path $Out "$Phase-rollcall.log") -Encoding utf8
        return
    }
    if (Test-Path $windowLog) { Copy-Item $windowLog (Join-Path $Out 'ttmt-rollcall.log') -Force }
    Get-ChildItem $env:TEMP -Directory -Filter 'ttmt-*' -ErrorAction SilentlyContinue |
        ForEach-Object {
            $log = Join-Path $_.FullName 'setup.log'
            if (Test-Path $log) { Copy-Item $log (Join-Path $Out "$($_.Name)-setup.log") -Force }
        }
}

function Assert-AdminFolder([string] $path, [string] $label) {
    $folder = Get-Item -LiteralPath $path
    Check ($folder.PSIsContainer -and -not ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint)) "$label is a directory"
    $acl = Get-Acl -LiteralPath $path
    Check ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Value -eq 'S-1-5-32-544') "$label owner is Administrators"
    $save = Join-Path $Out "sweep-$label.acl"
    & icacls.exe $path /save $save /q | Out-Host
    Check ($LASTEXITCODE -eq 0) "icacls read $label"
    $lines = @(Get-Content -LiteralPath $save -Encoding Unicode)
    $expected = 'D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)'
    Check ($lines.Count -eq 2 -and $lines[1] -ceq $expected) "$label exact protected DACL: $($lines[1])"
}

function Test-OldFolders($before, [string] $dir) {
    # Only the repair's own new protected window log can name its run id.
    $logs = @(Window-Logs | Where-Object { -not $before.ContainsKey($_) })
    $prefix = [regex]::Escape("setup writes its progress in $adminTemp\")
    $pattern = "(?m)$prefix(ttmt-rollcall-run-[a-f0-9]{32})\r?$"
    $repair = @($logs | Where-Object { (Get-Content -LiteralPath $_ -Raw) -cmatch $pattern })
    Check ($repair.Count -eq 1) 'one new repair log names a verified run'
    $match = [regex]::Match((Get-Content -LiteralPath $repair[0] -Raw), $pattern)
    $run = Join-Path $adminTemp $match.Groups[1].Value
    $logDir = Split-Path -Parent $repair[0]
    Assert-AdminFolder $run 'run'
    Assert-AdminFolder $logDir 'log'
    Copy-Item -LiteralPath $repair[0] -Destination (Join-Path $Out 'swept-repair.log')

    # Unique disposable fixtures. Leave them in the test VM so a failed
    # check never needs to clean up an untrusted folder or follow a link.
    $id = [guid]::NewGuid().ToString('N')
    $open = Join-Path $adminTemp "ttmt-rollcall-run-open-$id"
    $user = Join-Path $adminTemp "ttmt-rollcall-run-user-$id"
    $link = Join-Path $adminTemp "ttmt-rollcall-run-link-$id"
    $upper = Join-Path $adminTemp "TTMT-ROLLCALL-RUN-CASE-$id"
    $target = Join-Path $adminTemp "sweep-target-$id"
    New-Item -ItemType Directory -Path $open | Out-Null
    Check (-not (Get-Acl -LiteralPath $open).AreAccessRulesProtected) 'inherited fixture'
    $security = Get-Acl -LiteralPath $run
    foreach ($path in $upper,$target) {
        [IO.FileSystemAclExtensions]::Create([IO.DirectoryInfo]::new($path), $security)
    }
    Assert-AdminFolder $upper 'uppercase'
    New-Item -ItemType Junction -Path $link -Target $target | Out-Null
    Check ((Get-Item -LiteralPath $link).LinkType -eq 'Junction') 'junction fixture'

    $python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
    $helper = Join-Path $repo 'scripts\start_at_normal_level.py'
    $argsNormal = @('-B', ('"{0}"' -f $helper), '--timeout', '30', '--', ('"{0}"' -f $python),
                    '-I', '-B', '-c', '"import sys,os; os.mkdir(sys.argv[1])"', ('"{0}"' -f $user))
    $level = Start-And-Wait $python $argsNormal 60 'sweep-level'
    if ($level -eq 3) {
        Write-Host '::warning title=Roll Call sweep::No normal token. Testing a user-owned folder instead of lower-level creation.'
        $owned = Get-Acl -LiteralPath $run
        $owned.SetOwner([Security.Principal.WindowsIdentity]::GetCurrent().User)
        [IO.FileSystemAclExtensions]::Create([IO.DirectoryInfo]::new($user), $owned)
    } else {
        Check ($level -eq 0) 'created the lower-level fixture'
    }
    Check ((Get-Acl -LiteralPath $user).GetOwner([Security.Principal.SecurityIdentifier]).Value -ne 'S-1-5-32-544') 'non-admin owner'
    foreach ($path in $open,$user,$target,$upper) {
        [IO.File]::WriteAllText((Join-Path $path 'setup.log'), $id)
    }
    $aged = [DateTime]::UtcNow.AddDays(-3)
    foreach ($path in $run,$logDir,$open,$user,$upper) {
        [IO.Directory]::SetLastWriteTimeUtc($path, $aged)
    }
    # Set the junction's own time, without traversing it.
    $ageJunction = Join-Path $repo 'scripts\age_rollcall_junction.py'
    & $python -I -B $ageJunction $link $target ($aged.ToFileTimeUtc())
    Check ($LASTEXITCODE -eq 0) 'aged the junction itself'

    $trace = Join-Path $Out 'all-users-sweep.log'
    $code = Run-Setup @('/ALLUSERS','/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',
                        ('/DIR="{0}"' -f $dir), ('/LOG="{0}"' -f $trace), "/RCRUN=$id",
                        ('/RCPROGRESS="{0}\sweep.txt"' -f $Out), '/TASKS=desktopicon,startmenuicon')
    Check ($code -eq 0) "elevated sweep Setup exited successfully ($code)"
    $text = Get-Content -LiteralPath $trace -Raw
    Check ($text -notmatch 'old folder cleanup failed|runtime error') 'no sweep error'
    $removed = @([regex]::Matches($text, 'removed an old folder: ([^\r\n]+)') | ForEach-Object { $_.Groups[1].Value })
    Check ($removed.Count -eq 2) 'only two removals'
    foreach ($path in $run,$logDir) {
        Check ($removed -contains $path -and -not (Test-Path -LiteralPath $path)) "swept $path"
    }
    Check ((Get-Item -LiteralPath $link).LinkType -eq 'Junction') 'junction survived'
    foreach ($path in $open,$user,$target,$upper) {
        Check ([IO.File]::ReadAllText((Join-Path $path 'setup.log')) -ceq $id) "kept $path and its contents"
    }
}

function Test-Markers($markers) {
    $ok = $true
    foreach ($label in $markers.Keys) {
        $intact = $false
        try { $intact = [IO.File]::ReadAllText($markers[$label]) -ceq 'unchanged' } catch {}
        Write-Host "  marker  $label intact=$intact"
        if (-not $intact) { $ok = $false }
    }
    return $ok
}

function Save-WatcherEvents($subscriptions, $player, $outFile) {
    $bad = $false
    $events = @(Get-Event | Where-Object { $_.SourceIdentifier -in $subscriptions })
    "events=$($events.Count)" | Set-Content -LiteralPath $outFile
    foreach ($item in $events) {
        $change = $item.SourceEventArgs
        $area = if ($item.Sender.Path -eq $player) { 'player' } else { 'loader' }
        $errorEvent = $change -is [IO.ErrorEventArgs]
        $kind = if ($errorEvent) { 'Error' } else { $change.ChangeType }
        $unexpected = $errorEvent -or $area -eq 'player' -or
            $change.Name -like 'ttmt-*' -or $change.OldName -like 'ttmt-*'
        if ($unexpected) { $bad = $true }
        "$area $kind unexpected=$unexpected" | Add-Content -LiteralPath $outFile
    }
    return (-not $bad)
}

function Test-AllUsers {
    if (-not $elevated) {
        Write-Host '::warning title=Roll Call all-users::Requires an administrator session. Run this phase separately on the Windows test machine.'
        return
    }
    # Only on an empty disposable test machine. Ask the shell before
    # changing the environment, then require the real common links.
    $key = $uninstallKey.Replace('HKCU:', 'HKLM:')
    $dir = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) $AppName
    $commonPrograms = [Environment]::GetFolderPath('CommonPrograms')
    $commonDesktop = [Environment]::GetFolderPath('CommonDesktopDirectory')
    $group = Join-Path $commonPrograms $AppName
    $links = @(
        (Join-Path $commonDesktop "$AppName.lnk")
        (Join-Path $group "$AppName.lnk")
        (Join-Path $group "Uninstall $AppName.lnk")
    )
    foreach ($path in @($key, $uninstallKey, $dir, $group) + $links) {
        Check (-not (Test-Path -LiteralPath $path)) "clean test machine: $path absent"
    }

    $scratch = Join-Path ([IO.Path]::GetTempPath()) ("all-users-" + [guid]::NewGuid().ToString('N'))
    $player = Join-Path $scratch 'player'
    $loader = Join-Path $scratch 'loader'
    $decoy = Join-Path $scratch 'redirect'
    $fakeDesktop = Join-Path $decoy 'Desktop'
    $fakePrograms = Join-Path $decoy 'Microsoft\Windows\Start Menu\Programs'
    $fakeGroup = Join-Path $fakePrograms $AppName
    $markers = [ordered]@{
        Desktop = Join-Path $fakeDesktop "$AppName.lnk"
        StartMenu = Join-Path $fakeGroup "$AppName.lnk"
        Uninstall = Join-Path $fakeGroup "Uninstall $AppName.lnk"
        PlayerLog = Join-Path $player 'ttmt-rollcall.log'
    }
    New-Item -ItemType Directory -Force -Path $player,$loader,$fakeGroup,$fakeDesktop | Out-Null
    foreach ($file in $markers.Values) { Set-Content -LiteralPath $file -Value 'unchanged' -NoNewline }

    # GetTempPath uses TMP before TEMP. Keep Inno's protected is-*.tmp
    # bootstrap traffic separate. Detect even transient Roll Call writes.
    $saved = @{}
    $watchers = @()
    $subscriptions = @()
    try {
        foreach ($name in 'TEMP','TMP','PUBLIC','PROGRAMDATA') {
            $saved[$name] = [Environment]::GetEnvironmentVariable($name)
        }
        $env:TEMP = $player
        $env:TMP = $loader
        foreach ($root in $player,$loader) {
            $watch = [IO.FileSystemWatcher]::new($root)
            $watchers += $watch
            $watch.InternalBufferSize = 65536
            # Inno's own protected bootstrap subtrees can contain the
            # entire extracted payload. Watch just their parent here.
            $watch.IncludeSubdirectories = ($root -eq $player)
            foreach ($eventName in 'Created','Changed','Deleted','Renamed','Error') {
                $source = 'ttmt-' + [guid]::NewGuid().ToString('N')
                Register-ObjectEvent $watch $eventName -SourceIdentifier $source | Out-Null
                $subscriptions += $source
            }
            $watch.EnableRaisingEvents = $true
        }
        $code = Run-Setup @('/ALLUSERS','/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',
                            "/DIR=`"$dir`"", '/TASKS=desktopicon,startmenuicon')
        Check ($code -eq 0 -and (Test-Path $key)) 'the elevated seed installed in HKLM'
        Check ((Get-ItemProperty $key).'Inno Setup: App Path' -eq $dir) 'the machine record names this install'
        $mark = Mark-Log
        $code = Run-Setup @((Test-Switch))
        $log = Log-Since $mark
        Check ($code -eq 0 -and $log.Contains('state: maint') -and
               $log.Contains('install finished') -and $log.Contains('/ALLUSERS')) 'Repair used the machine record'
        Check (Test-Path (Join-Path $dir 'ToonTownMultiTool.exe')) 'repaired program present'
        foreach ($link in $links) { Check (Test-Path -LiteralPath $link) "common link present: $link" }
        Test-OldFolders $mark $dir
        # Even a known-folder lookup can now give a different answer.
        # Uninstall must remove only the shortcuts recorded during install.
        $env:PUBLIC = $decoy
        $env:PROGRAMDATA = $decoy
        $probe = Join-Path $repo 'scripts\rollcall_shell_check.py'
        $answers = @(python -I -B $probe $commonDesktop $fakeDesktop $commonPrograms $fakePrograms)
        $answers | ForEach-Object { Write-Host "  shell   $_" }
        Check ($LASTEXITCODE -eq 0) 'compared the common folders in a fresh process'
        if ($answers -cnotcontains 'PublicDesktop=decoy') {
            Fail 'PublicDesktop did not follow the PUBLIC override on this runner. The decoy cannot test the uninstall.'
        }
        $mark = Mark-Log
        $unins = Join-Path $dir 'unins000.exe'
        Check (Test-Markers $markers) 'all four markers are intact immediately before uninstall'
        $null = Start-And-Wait $unins (Test-Switch) 120
        $log = Wait-Log $mark @('temp copy removed','temp copy still there','failed at step') 240
        Check ($log.Contains('uninstall finished') -and $log.Contains('temp copy removed')) 'uninstall and cleaner finished'
        Check ($log -match 'setup writes its progress in .*ttmt-rollcall-run-') 'the protected progress folder passed verification'
        foreach ($path in @($key, $dir, $group) + $links) {
            Check (-not (Test-Path -LiteralPath $path)) "machine uninstall removed $path"
        }
    } finally {
        try {
            Start-Sleep -Milliseconds 500
            foreach ($watch in $watchers) { $watch.EnableRaisingEvents = $false }
            $markersOk = Test-Markers $markers
            $watchersOk = Save-WatcherEvents $subscriptions $player (Join-Path $Out 'all-users-watchers.log')
        } finally {
            foreach ($watch in $watchers) { $watch.Dispose() }
            foreach ($source in $subscriptions) {
                Unregister-Event -SourceIdentifier $source
                Remove-Event -SourceIdentifier $source -ErrorAction SilentlyContinue
            }
            foreach ($name in $saved.Keys) {
                # Passing $null to the string overload can leave an empty variable.
                if ($null -eq $saved[$name]) { [Environment]::SetEnvironmentVariable($name, [NullString]::Value) }
                else { [Environment]::SetEnvironmentVariable($name, $saved[$name]) }
            }
        }
    }
    Check $markersOk 'all four markers are intact'
    if (-not $watchersOk) { Fail 'unexpected player temp activity or watcher error (see all-users-watchers.log)' }
    Write-Host '  ok    no player TEMP activity and no Roll Call files in the loader TMP'
}

$mark = Mark-Log
$phaseMark = $mark
$originalPath = $env:PATH
try {
    switch ($Phase) {
        'all-users' { Test-AllUsers }

        'cancel' {
            Check (-not (Test-Path $uninstallKey)) 'clean machine: no install recorded'
            $code = Run-Setup @("/LOG=`"$Out\setup-cancel-first.log`"",
                                (Test-Switch '' '--test-cancel-at 300'))
            Show-Log $mark
            $log = Log-Since $mark
            Check ($log.Contains("setup ") -and $log.Contains('starting the install window')) 'Setup stamp: handed over to the window'
            Check ($log.Contains('engine inno install:')) 'window stamp: install window, real engine'
            Check ($log.Contains('test: stopping the install at')) 'the stop was asked mid-copy'
            Check ($log.Contains('cancelled; the PC is as it was')) 'the engine saw the rollback finish'
            Check ($code -eq 2) "Setup exit code is the window's 'cancelled' (2), got $code"
            Check (-not (Test-Path $appDir)) "nothing left in $appDir"
            Check (-not (Test-Path $uninstallKey)) 'no uninstall entry'
            Check (-not (Test-Path $startMenu)) 'no Start Menu entry'
            Check (-not (Test-Path $desktop)) 'no desktop shortcut'
            Check (-not (Test-Path $settings)) 'no settings written'
            $left = Get-ChildItem $env:TEMP -Directory -Filter 'ttmt-setup-*' -ErrorAction SilentlyContinue
            Check (-not $left) "no run folder left in TEMP ($($left.Name -join ', '))"
        }

        'install' {
            $code = Run-Setup @("/LOG=`"$Out\setup-install-first.log`"",
                                (Test-Switch))
            Show-Log $mark
            $log = Log-Since $mark
            Check ($log.Contains('engine inno install:')) 'window stamp'
            Check ($log.Contains('install finished')) 'the engine finished'
            Check ($code -eq 0) "Setup exit code 0, got $code"
            Check (Test-Path $appExe) "the app is in $appDir"
            Check (Test-Path (Join-Path $appDir 'rollcall\rollcall.exe')) 'the uninstall window is installed with it'
            Check (Test-Path $uninstallKey) 'per-user uninstall entry'
            $path = (Get-ItemProperty $uninstallKey).'Inno Setup: App Path'
            Check ($path -eq $appDir) "recorded folder is $appDir ($path)"
            Check (Test-Path $startMenu) 'Start Menu entry (window default: on)'
            Check (Test-Path $desktop) 'desktop shortcut (window default: on)'
            Check (Test-Path $settings) 'choices saved as the player'
            $json = Get-Content $settings -Raw | ConvertFrom-Json
            Check ($json.check_for_updates_at_startup -eq $true) 'check_for_updates_at_startup saved'
            Check (-not (Test-Path "$appDir.previous-version")) 'no backup folder'
            Self-Check 'selfcheck-install'
        }

        'fail' {
            Require-Install
            $marker = Join-Path $appDir '_internal\rollcall-ci-marker.txt'
            Set-Content -Path $marker -Value 'the previous version'
            $before = (Get-ChildItem $appDir -Recurse -File).Count
            $code = Run-Setup @("/LOG=`"$Out\setup-fail-first.log`"",
                                (Test-Switch '' '--test-fail-at 500'))
            Show-Log $mark
            $log = Log-Since $mark
            Check ($log.Contains('failed at step 1')) 'the copy step failed'
            Check ($log.Contains('restored=True')) 'Setup put the previous version back'
            Check ($log.Contains('intact=True')) 'the window was told the previous version is intact'
            Check ($code -eq 1) "Setup exit code is the window's 'failed' (1), got $code"
            Check (Test-Path $marker) 'the previous files are back (marker file survived)'
            $after = (Get-ChildItem $appDir -Recurse -File).Count
            Check ($after -eq $before) "same file count as before ($before -> $after)"
            Check (-not (Test-Path "$appDir.previous-version")) 'no backup folder left'
            Check (-not (Test-Path "$appDir.removing")) 'no trash folder left'
            Check (Test-Path $uninstallKey) 'still installed'
            Self-Check 'selfcheck-fail'
            Remove-Item $marker
        }

        'update' {
            Require-Install
            # A stand-in for the running app: the real handoff code, in a
            # Python process that exits as soon as it returns True (what the
            # app does: it quits), exactly like "Restart & update". It runs
            # in the install folder, as the app does when started from its
            # shortcuts: Setup must not inherit that folder, or the update
            # cannot move the installed version aside.
            #
            # The runner runs everything as administrator, and a MultiTool
            # that runs as administrator runs no update (utils/update_level.py).
            # So the stand-in runs twice: at the runner's level, where an
            # elevated copy must refuse and start nothing; then at the normal
            # level (scripts/start_at_normal_level.py), where the update runs.
            # The running image must actually be in the install directory.
            # A working directory alone does not identify the install.
            $standExe = Join-Path $appDir 'ttmt-check-python.exe'
            $python = python -c "import sys; print(sys._base_executable)"
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $python -PathType Leaf)) {
                Fail 'Could not locate the test Python interpreter'
            }
            if (Test-Path -LiteralPath $standExe) { Fail 'The stand-in already exists' }
            Copy-Item -LiteralPath $python -Destination $standExe
            $setupHash = (Get-FileHash -LiteralPath $Setup -Algorithm SHA256).Hash.ToLowerInvariant()
            $stand = @"
import os, sys
sys.path.insert(0, sys.argv[1])
from utils.game_start import running_elevated
print('LEVEL elevated=%s' % running_elevated(), flush=True)
from utils.rollcall.handoff import start_update_window
ok = start_update_window(sys.argv[2], app_pid=os.getpid(), from_version='v0.0.1-ci', sha256='$setupHash')
print('HANDOFF', ok, os.getpid(), flush=True)
sys.exit(0 if ok else 1)
"@
            Set-Content -Path (Join-Path $Out 'standin.py') -Value $stand
            $standArgs = @("`"$(Join-Path $Out 'standin.py')`"", "`"$repo`"", "`"$Setup`"")
            # The copied interpreter still needs its own DLL and standard
            # library. Its base installation is on PATH for this phase only.
            $env:PATH = (Split-Path -Parent $python) + ';' + $env:PATH
            Write-Host '  -- the stand-in at the runner''s level'
            $code = Start-And-Wait $standExe $standArgs 120 'standin-runner' $appDir
            $said = Get-Content (Join-Path $Out 'standin-runner.out') -Raw
            if ($said -match 'LEVEL elevated=True') {
                Check ($code -eq 1 -and $said.Contains('HANDOFF False')) 'as administrator: the handoff refused'
                Check ($said.Contains('starting the update window refused')) 'as administrator: the refusal line'
                Start-Sleep -Seconds 3
                Check ((Log-Since $mark) -notmatch 'starting the update window|update run:|engine inno update:') 'as administrator: no update window started'
            } else {
                Write-Host '::warning title=Roll Call update::The elevated refusal needs an administrator session. Running the player handoff here.'
                Check ($code -eq 0) 'the handoff returned True once the update window was up'
            }
            $updated = $true
            if ($said -match 'LEVEL elevated=True') {
                Write-Host '  -- the stand-in at the normal level'
                $helper = Join-Path $repo 'scripts\start_at_normal_level.py'
                $normalArgs = @("`"$helper`"", '--cwd', "`"$appDir`"", '--timeout', '110',
                                '--', "`"$standExe`"") + $standArgs
                $code = Start-And-Wait $python $normalArgs 120 'standin' $Out
                $said = Get-Content (Join-Path $Out 'standin.out') -Raw
                if ($said.Contains('NO NORMAL LEVEL ON THIS RUNNER')) {
                    # This runner's restricted copy of its administrator token
                    # still reads elevated: the update at the normal level is
                    # proven on the test PC instead. A warning, not a failure.
                    Write-Host '::warning title=Roll Call update::NO NORMAL LEVEL ON THIS RUNNER: the update through the app handoff was not run here; it is checked on the test PC'
                    Start-Sleep -Seconds 3
                    Check ((Log-Since $mark) -notmatch 'starting the update window|update run:|engine inno update:') 'no update window started at either level'
                    Remove-Item -LiteralPath $standExe
                    $updated = $false
                } else {
                    Check ($said -match 'LEVEL elevated=False') 'the stand-in reads itself as not administrator'
                    Check ($code -eq 0) 'the handoff returned True once the update window was up'
                }
            }
            if ($updated) {
                # The updater window opens the app from Done, a moment after the
                # engine finished, then closes.
                $log = Wait-Log $mark @(': started', ': did not start', 'failed at step') 240
                Show-Log $mark
                Show-Glowup-Run $log
                Check ($log.Contains('update run: the updater window takes it')) 'the updater window took the handoff'
                Check ($log.Contains('glowup window, engine=inno')) 'window stamp'
                Check ($log.Contains('ready file')) 'the window told the app to quit'
                Check (-not $log.Contains('backup in-use')) 'nothing held the install folder (Setup was not started in it)'
                Check ($log.Contains('backup=ok')) 'Setup moved the installed version aside before copying'
                Check ($log.Contains('update finished')) 'the update finished'
                Check ($log.Contains('split=')) 'the run measured its split'
                Check ($log -match 'open .*ToonTownMultiTool\.exe: started') 'the window reopened the app'
                Start-Sleep -Seconds 3
                Check (App-Running) 'the app is running from the install folder'
                Check (-not (Test-Path "$appDir.previous-version")) 'no backup folder left'
            }
        }

        'updater' {
            Require-Install
            Check ([bool]$Updater -and (Test-Path $Updater)) "the Updater is here ($Updater)"
            $realBuild = Installed-Build
            $realVersion = (Get-ItemProperty $brandKey).AppVersion
            $realDisplay = (Get-ItemProperty $uninstallKey).DisplayVersion

            Write-Host '  -- already current'
            $code = Run-Updater @("/LOG=`"$Out\updater-current.log`"", (Test-Switch '\current'))
            $log = Log-Since $mark
            Check ($log.Contains('starting the glowup window')) 'the Updater opened the updater window'
            Check ($log.Contains('engine inno glowup:')) 'window stamp'
            Check ($log.Contains('state: current')) 'it says the PC is already on this version'
            Check (-not $log.Contains('glowup run:')) 'Setup did not run'
            Check ($code -eq 0) "exit code 0, got $code"

            Write-Host '  -- the app open: Close it for me, then the update'
            Make-Older
            if (-not (App-Running)) {
                Start-Process -FilePath $appExe -WorkingDirectory $env:TEMP | Out-Null
                Start-Sleep -Seconds 8
            }
            Check (App-Running) 'the app is open before the update'
            $mark = Mark-Log
            $code = Run-Updater @("/LOG=`"$Out\updater-update.log`"", (Test-Switch '\update'))
            $log = Wait-Log $mark @(': started', ': did not start', 'failed at step') 60
            Show-Log $mark
            Show-Glowup-Run $log
            Check ($log.Contains('state: running')) 'the window saw the app open'
            Check ($log.Contains(': accepted')) 'the app took the quit request (Close it for me)'
            Check ($log.Contains('glowup finished')) 'the update finished'
            Check ($log.Contains('split=')) 'the run measured its split'
            Check ($code -eq 0) "exit code 0, got $code"
            Check ((Installed-Build) -eq $realBuild) "the install is on build $realBuild again ($(Installed-Build))"
            Check (-not (Test-Path "$appDir.previous-version")) 'no backup folder left'
            Check (-not (Test-Path "$appDir.removing")) 'no trash folder left'
            Start-Sleep -Seconds 3
            Check (App-Running) 'the window opened the app again'

            Write-Host '  -- a forced failure puts the old version back'
            Make-Older
            $marker = Join-Path $appDir '_internal\rollcall-ci-marker.txt'
            Set-Content -Path $marker -Value 'the previous version'
            $before = (Get-ChildItem $appDir -Recurse -File).Count
            $mark = Mark-Log
            $code = Run-Updater @("/LOG=`"$Out\updater-fail.log`"", (Test-Switch '\fail' '--test-fail-at 500'))
            $log = Log-Since $mark
            Show-Log $mark
            Check ($log.Contains('restored=True')) 'Setup put the previous version back'
            Check ($log.Contains('intact=True')) 'the window was told the previous version is intact'
            Check ($code -eq 1) "exit code 1 (failed), got $code"
            Check (Test-Path $marker) 'the previous files are back (marker file survived)'
            $after = (Get-ChildItem $appDir -Recurse -File).Count
            Check ($after -eq $before) "same file count as before ($before -> $after)"
            Check ((Installed-Build) -eq 1) "the registry is the previous version's again ($(Installed-Build))"
            Check (-not (Test-Path "$appDir.previous-version")) 'no backup folder left'
            Check (-not (Test-Path "$appDir.removing")) 'no trash folder left'

            Write-Host '  -- a cancel during the copy leaves the old version'
            # The failed run keeps its folder (Details opens its log).
            $kept = @(Get-ChildItem $env:TEMP -Directory -Filter 'ttmt-glowup-*' -ErrorAction SilentlyContinue |
                ForEach-Object { $_.Name })
            $mark = Mark-Log
            $code = Run-Updater @("/LOG=`"$Out\updater-cancel.log`"", (Test-Switch '\cancel' '--test-cancel-at 300'))
            $log = Log-Since $mark
            Show-Log $mark
            Show-Glowup-Run $log
            Check ($log.Contains('test: stopping the update at')) 'the stop was asked mid-copy'
            Check ($log.Contains('cancelled; the PC is as it was')) 'the engine saw the rollback finish'
            Check ($code -eq 2) "exit code 2 (cancelled), got $code"
            Check (Test-Path $marker) 'the previous files are there (marker file survived)'
            $after = (Get-ChildItem $appDir -Recurse -File).Count
            Check ($after -eq $before) "same file count as before ($before -> $after)"
            Check ((Installed-Build) -eq 1) "the registry is the previous version's ($(Installed-Build))"
            Check (-not (Test-Path "$appDir.previous-version")) 'no backup folder left'
            Check (-not (Test-Path "$appDir.removing")) 'no trash folder left'
            $left = @(Get-ChildItem $env:TEMP -Directory -Filter 'ttmt-glowup-*' -ErrorAction SilentlyContinue |
                Where-Object { $kept -notcontains $_.Name })
            Check ($left.Count -eq 0) "no run folder left in TEMP ($($left.Name -join ', '))"

            Remove-Item $marker
            Set-ItemProperty $brandKey -Name BuildNumber -Value $realBuild -Type DWord
            Set-ItemProperty $brandKey -Name AppVersion -Value $realVersion
            Set-ItemProperty $uninstallKey -Name DisplayVersion -Value $realDisplay
        }

        'uninstall' {
            Require-Install
            $unins = Join-Path $appDir 'unins000.exe'
            Check (Test-Path $unins) 'uninstaller present'
            $running = Get-Process -Name ToonTownMultiTool -ErrorAction SilentlyContinue
            Write-Host "  app running before: $([bool]$running)"
            $code = Start-And-Wait $unins @("/LOG=`"$Out\uninstall-first.log`"", (Test-Switch)) 120
            Write-Host "  unins000.exe handed over and exited ($code)"
            $log = Wait-Log $mark @('uninstall finished', 'failed at step') 240
            Show-Log $mark
            Check ($log.Contains('starting the uninstall window')) 'uninstaller stamp: handed over'
            Check ($log.Contains('engine inno uninstall:')) 'window stamp'
            if ($running) {
                Check ($log.Contains(': accepted')) 'the running app took the quit request'
            }
            Check ($log.Contains('uninstall finished')) 'the engine finished'
            Check (-not (Test-Path $appDir)) "$appDir removed"
            Check (-not (Test-Path $uninstallKey)) 'uninstall entry removed'
            Check (-not (Test-Path $startMenu)) 'Start Menu entry removed'
            Check (-not (Test-Path $desktop)) 'desktop shortcut removed'
            Check (Test-Path $settings) 'user data kept (the box was not ticked)'
            Check (-not (Get-Process -Name ToonTownMultiTool -ErrorAction SilentlyContinue)) 'the app is closed'
            # The window ran from a temp copy and leaves a cleaner behind for
            # it, which retries for up to a minute while the window's files
            # stay locked and then logs what became of the folder.
            $log = Wait-Log $mark @('temp copy removed', 'temp copy still there',
                                    'could not start the cleaner', 'no cleaner:') 90
            ($log -split "`r?`n") | Where-Object { $_ -like '*temp copy*' } |
                ForEach-Object { Write-Host "  $_" }
            $copyRoot = if ($elevated) { $adminTemp } else { $env:TEMP }
            $copies = Get-ChildItem $copyRoot -Directory -Filter 'ttmt-rollcall-uninstall-*' -ErrorAction SilentlyContinue
            foreach ($copy in $copies) {
                Get-ChildItem $copy.FullName -Recurse -File -ErrorAction SilentlyContinue |
                    Select-Object -First 10 | ForEach-Object { Write-Host "  left  $($_.FullName)" }
            }
            Check ($log.Contains('temp copy: cleaner started')) 'the window started a cleaner for its temp copy'
            Check ($log.Contains('temp copy removed')) 'the cleaner removed the temp copy'
            Check (-not $copies) "the window's temp copy is gone ($($copies.Name -join ', '))"
        }

        'updater-absent' {
            Check ([bool]$Updater -and (Test-Path $Updater)) "the Updater is here ($Updater)"
            Check (-not (Test-Path $uninstallKey)) 'no install recorded'
            $code = Run-Updater @("/LOG=`"$Out\updater-absent.log`"", (Test-Switch))
            $log = Log-Since $mark
            Show-Log $mark
            Check ($log.Contains('engine inno glowup:')) 'window stamp'
            if (-not $elevated) { Check ($log.Contains('toon=default:not-installed')) 'no toon looked up' }
            Check ($log.Contains('state: absent')) "it says the app isn't on this PC"
            Check ($code -eq 0) "exit code 0, got $code"
            Write-Host '  -- a silent run without the window'
            $code = Run-Updater @('/VERYSILENT', '/SUPPRESSMSGBOXES', "/LOG=`"$Out\updater-absent-silent.log`"")
            Check ($code -ne 0) "the silent Updater refused (exit $code)"
            Check ((Get-Content "$Out\updater-absent-silent.log" -Raw).Contains('never installs fresh')) 'its log says why'
            Check (-not (Test-Path $appDir)) "nothing in $appDir"
            Check (-not (Test-Path $uninstallKey)) 'no uninstall entry'
            Check (-not (Test-Path $startMenu)) 'no Start Menu entry'
        }
    }
    Write-Host "ROLLCALL $($Phase.ToUpper()) OK"
}
catch {
    Save-Screen "$Phase-failed"
    Stop-Leftovers
    throw
}
finally {
    $env:PATH = $originalPath
    Copy-Logs
}
