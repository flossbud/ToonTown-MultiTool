; ToonTown MultiTool — Inno Setup script
; Driven by /D defines from CI (build-windows.yml): MyAppVersion, MyAppName, MyAppId,
; MyAppFlavor (stable|beta), ConfigDirName, OutputBaseFilename, MyBuildNumber,
; MyPayloadBytes (installed size, shown by the install window; 0 = not shown).
;
; Local build example (from repo root):
;   ISCC.exe /DMyAppVersion=vDEV /DMyAppName="ToonTown MultiTool" \
;            /DMyAppId={8B2F4F8C-...} /DMyAppFlavor=stable \
;            /DConfigDirName=toontown_multitool \
;            /DOutputBaseFilename=ToonTownMultiTool-Setup-vDEV \
;            packaging\windows\installer.iss
;
; ── The rule for elevated runs ────────────────────────────────────────────
; An elevated process of ours writes only in an admin-only folder it made
; itself. Setup and the uninstaller as administrator, the uninstall window
; they start and its temp-copy cleaner: none of them opens, writes or deletes
; a path the player's programs chose (%TEMP%, /LOG, /RCPROGRESS, /RCLOG,
; /RCREADY). Their folders are {win}\Temp\ttmt-rollcall-run-* (progress),
; -log-* (the window log) and -uninstall-* (the window's copy), made with
; RcMakeAdminOnlyDir; RcTempDir refuses to run as administrator.
;
; ── How a run goes ─────────────────────────────────────────────────────────
; Setup is the only installer and the only thing that changes the PC. The
; windows the player sees (install, update, uninstall) are a small program of
; their own, "rollcall", carried inside Setup (dist\rollcall). Its engine is
; utils/rollcall/engine_inno.py; the flags below are its protocol.
;
; Double-click (not silent): InitializeSetup unpacks rollcall to {tmp}, runs it
; as the player and waits, then exits with its exit code: the wizard never
; shows. When rollcall is missing or exits with RC_EXIT_NO_WINDOW, the stock
; wizard below runs instead (the safety net). /RCWIZARD forces the wizard.
;
; The window then runs THIS Setup again, silently, with the player's choices
; and /RCPROGRESS=<file>. That second instance does the install and appends
; one line per event to <file> (see RcLine); <file>.pause and <file>.cancel
; are the window's requests. /RCMODE=update /RCPID= /RCFROM= /RCREADY= start
; the update window instead (the running app passes them; utils/rollcall/
; handoff.py), and /RCSHA256= is this Setup's checksum as the app checked it,
; passed to the window as --sha256. Only a separate desktop-test build
; (/DRollcallTestArgs=1) understands /RCARGS or /RCTESTFAIL. Never publish it.
;
; Silent runs WITHOUT /RCPROGRESS are the legacy path (older apps update with
; /SILENT /SUPPRESSMSGBOXES /RELAUNCH=1, and admins deploy with /VERYSILENT):
; they behave as they always did.
;
; unins000.exe (not silent) hands over to the rollcall uninstall window, which
; runs it again with /VERYSILENT /RCRUN=<id> /RCPROGRESS=<file>.
; As administrator the uninstaller uses only the id to make a fresh folder.
;
; /DUpdaterBuild=1 builds the Updater (ToonTownMultiTool-Updater-<version>.exe):
; the same payload and windows, but a double-click opens the updater window
; (rollcall --mode glowup), and it never installs fresh, silent or not. With
; no install found, its window says so; without a window, a message box does.

#ifndef RollcallTestArgs
  #define RollcallTestArgs "0"
#endif

#ifndef MyAppName
  #define MyAppName "ToonTown MultiTool"
#endif
#ifndef MyAppVersion
  #define MyAppVersion "vDEV"
#endif
#ifndef MyAppId
  #error "MyAppId must be supplied via /DMyAppId={...GUID...}"
#endif
#ifndef MyAppFlavor
  #define MyAppFlavor "stable"
#endif
#ifndef ConfigDirName
  #define ConfigDirName "toontown_multitool"
#endif
#ifndef OutputBaseFilename
  #ifdef UpdaterBuild
    #define OutputBaseFilename "ToonTownMultiTool-Updater-" + MyAppVersion
  #else
    #define OutputBaseFilename "ToonTownMultiTool-Setup-" + MyAppVersion
  #endif
#endif
#ifdef UpdaterBuild
  #define BuildKind "updater"
#else
  #define BuildKind "setup"
#endif
#ifndef MyBuildNumber
  #define MyBuildNumber "0"
#endif
#ifndef MyPayloadBytes
  #define MyPayloadBytes "0"
#endif
#ifndef PayloadDir
  #define PayloadDir SourcePath + "..\..\dist\ToonTownMultiTool"
#endif
#ifndef RollcallDir
  #define RollcallDir SourcePath + "..\..\dist\rollcall"
#endif
#ifndef RollcallExe
  #define RollcallExe "rollcall.exe"
#endif
#if FileExists(RollcallDir + "\" + RollcallExe)
  #define HaveRollcall
  #define RollcallState "bundled"
#else
  #define RollcallState "absent"
  #pragma message "rollcall build not found at " + RollcallDir + ": this Setup will only have the wizard"
#endif

[Setup]
; AppId GUIDs from guids.env arrive wrapped in {...}. The leading `{` must be
; doubled or Inno parses the value as a constant lookup ("Unknown constant").
AppId={{#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
; VersionInfoVersion intentionally omitted: MyAppVersion has a `v` prefix
; and pre-release suffix; Inno's VersionInfoVersion requires plain numeric
; MAJOR.MINOR.PATCH[.BUILD]. The build number is still persisted via
; [Registry] below for IsUpgrade/ConfirmDowngrade checks.
AppPublisher=flossbud
AppPublisherURL=https://github.com/flossbud/ToonTownMultiTool-v2
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=no
PrivilegesRequired=lowest
; Inno 6.7's default, written out so that an older compiler fails here
; instead of building without it: an elevated Setup or uninstaller does not
; follow a junction or symbolic link a program without administrator rights
; made (Windows 11, and Windows 10 22H2 with its updates).
RedirectionGuard=yes
; No "Select Setup Install Mode" dialog: the install window decides (per user
; by default, the existing install's mode on an upgrade, all users only when
; the chosen folder needs it) and passes /CURRENTUSER or /ALLUSERS. Without
; "dialog", Inno ignores UsePreviousPrivileges, so InitializeSetup re-runs a
; run that did not choose a mode with /ALLUSERS when the existing install is
; an all-users one (RcNeedsAllUsersRespawn): legacy silent updates of such an
; install keep updating it in place, as they did with the dialog allowed.
PrivilegesRequiredOverridesAllowed=commandline
; The external declarations below use 32-bit Cardinal handles and pointers.
; Inno 6 builds x86 Setup only. Keep that choice explicit from Inno 7 on.
#if Ver >= 0x07000000
SetupArchitecture=x86
#endif
ArchitecturesInstallIn64BitMode=x64
WizardStyle=modern
WizardSizePercent=120
WizardImageFile=wizard-image.png
WizardSmallImageFile=wizard-small-image.png
UninstallDisplayIcon={app}\ToonTownMultiTool.exe
OutputDir=Output
OutputBaseFilename={#OutputBaseFilename}
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
; Close the running app to release its file locks during an upgrade, but do NOT
; let the Restart Manager relaunch it. The in-app updater quits the app itself
; and asks the installer to reopen it via the /RELAUNCH [Run] entry; an RM
; auto-restart would race that and could double-launch.
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "startmenuicon"; Description: "Create a &Start Menu entry"; GroupDescription: "Shortcuts:"
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked
Name: "keepalive";   Description: "Enable &Keep-Alive on first launch (TOS warning applies)"; GroupDescription: "Keep-Alive:"; Flags: unchecked
Name: "checkupdates"; Description: "Check for &updates at startup"; GroupDescription: "Updates:"
Name: "launchapp";   Description: "&Launch {#MyAppName} after install"; GroupDescription: "After install:"

[Registry]
Root: HKA; Subkey: "Software\flossbud\{#MyAppName}"; ValueType: dword; ValueName: "BuildNumber"; ValueData: "{#MyBuildNumber}"; Flags: uninsdeletevalue; Check: RcShortcutsCheckpoint
Root: HKA; Subkey: "Software\flossbud\{#MyAppName}"; ValueType: string; ValueName: "AppVersion"; ValueData: "{#MyAppVersion}"; Flags: uninsdeletevalue; Check: RcShortcutsCheckpoint

[InstallDelete]
; Never deletes anything (its Check returns False). It is the hook that runs
; after the Restart Manager closed the app and before any folder or file is
; touched: a window-driven run moves the existing install aside here.
;
; Where a window-driven run can be stopped: Inno swallows exceptions raised in
; a Check (the entry is skipped and the install carries on) and in Before/
; AfterInstall, but an exception while it expands a file's destination is a
; file error, which with /SUPPRESSMSGBOXES aborts the install and rolls it
; back (exit code 5). So the files' DestDir is {code:RcFileDestDir}: it returns
; {app}, and raises there to stop the run (cancel, a failed move-aside, the
; /RCTESTFAIL test hook). The Checks below only mark steps and hold a pause.
Type: files; Name: "{app}\.rollcall-hook"; Check: RcBeforeFiles

[Files]
#ifdef HaveRollcall
; The windows, FIRST so a double-click unpacks them from the head of the solid
; stream. One copy for {tmp} (dontcopy: the double-click extracts it), one in
; {app}\rollcall for the uninstaller. Same source, stored once.
Source: "{#RollcallDir}\*"; DestDir: "{tmp}\rollcall"; Flags: dontcopy recursesubdirs createallsubdirs
Source: "{#RollcallDir}\*"; DestDir: "{code:RcFileDestDir}\rollcall"; Flags: ignoreversion recursesubdirs createallsubdirs; BeforeInstall: RcFileStarting
#endif
Source: "{#PayloadDir}\*"; DestDir: "{code:RcFileDestDir}"; Flags: ignoreversion recursesubdirs createallsubdirs; BeforeInstall: RcFileStarting

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\ToonTownMultiTool.exe"; Tasks: startmenuicon; Check: RcShortcutsCheckpoint
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"; Tasks: startmenuicon; Check: RcShortcutsCheckpoint
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\ToonTownMultiTool.exe"; Tasks: desktopicon; Check: RcShortcutsCheckpoint

[Run]
; Persist the wizard's checkbox choices into settings.json. The just-installed
; EXE owns the merge logic (utils.installer_merge); we just call it with flags.
; A window-driven run skips it: the window runs the same command itself, as
; the player, after Setup returns (its "Saving your choices" step).
; runasoriginaluser: as the player who started Setup, never as the
; administrator an all-users Setup raised itself to (it is their settings).
Filename: "{app}\ToonTownMultiTool.exe"; \
  Parameters: "--apply-installer-config --check-updates={code:CheckUpdatesFlag} --keep-alive={code:KeepAliveFlag}"; \
  Flags: runhidden waituntilterminated runasoriginaluser; \
  Check: RcNotWindowRun

; Launch the app if the user kept the "Launch" checkbox (interactive install).
Filename: "{app}\ToonTownMultiTool.exe"; \
  Description: "Launch {#MyAppName}"; \
  Flags: nowait postinstall skipifsilent; \
  Tasks: launchapp

; Reopen the app after a silent in-app update. The updater passes /RELAUNCH=1
; and closes the running app; skipifsilent on the entry above means it would
; otherwise stay closed, which reads to the user as "nothing happened".
; runasoriginaluser: the app comes back at the player's level, not as the
; administrator an all-users Setup raised itself to.
Filename: "{app}\ToonTownMultiTool.exe"; \
  Flags: nowait runasoriginaluser; \
  Check: WantSilentRelaunch

[UninstallDelete]
; The user-data purge is handled in [Code] via InitializeUninstall + DelTree
; so the channel-specific config dir is removed only when the user opts in.
; A backup or trash folder a window-driven update left behind (it never does
; on a run that ends normally) goes with the app.
Type: filesandordirs; Name: "{app}.previous-version"
Type: filesandordirs; Name: "{app}.removing"

[Code]
const
  // rollcall's exit code for "no window could be shown": Setup falls back to
  // its own wizard (install) or tells the app (update). Keep in step with
  // utils/rollcall/engine_inno.py EXIT_NO_WINDOW.
  RC_EXIT_NO_WINDOW = 3;
  // Setup ran as administrator and could not make its own run folder (the
  // name was taken): it wrote and started nothing. utils/rollcall/protocol.py
  // SETUP_NO_RUN_DIR.
  RC_EXIT_NO_RUN_DIR = 70;
  RC_ADMIN_ONLY = 'O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)';
  RC_OWNER_DACL = 5;  // OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
  RC_BACKUP_SUFFIX = '.previous-version';
  RC_TRASH_SUFFIX = '.removing';

var
  KeepAliveShortNote:          TLabel;
  UpdatesExplainer:            TLabel;
  KeepAliveConsentPage:        TWizardPage;
  KeepAliveConsentHeading:     TLabel;
  KeepAliveConsentDisclaimer:  TLabel;
  KeepAliveConsentTOS:         TLabel;
  KeepAliveConsentPrompt:      TLabel;
  KeepAliveTaskIndex:          Integer;
  BtnConsentDecline:           TButton;
  BtnConsentAccept:            TButton;

  // Window-driven silent run: where its progress lines go ('' on every
  // other run), and the window's file whose .pause and .cancel are its
  // requests (/RCPROGRESS=<file>). The same file at the player's level; as
  // administrator the lines go to a folder Setup made itself (RcAdminRunFile).
  RcProgressFile:      String;
  RcRequestFile:       String;
  RcAdminLog:          String;
  RcAdminLogTried:     Boolean;
  RcStep:              Integer;
  RcCopying:           Boolean;
  RcHookDone:          Boolean;
  RcBackupFailed:      Boolean;
  RcLastPermille:      Integer;
  RcAppDir:            String;
  RcBackupDir:         String;
  RcInstallSucceeded:  Boolean;
#if RollcallTestArgs == "1"
  RcTestFailAt:        Integer;
  RcTestFailNow:       Boolean;
#endif
  RcSavedRegValid:     Boolean;
  RcSavedBuild:        Cardinal;
  RcSavedVersion:      String;

function RcGetCurrentProcessId: Cardinal;
  external 'GetCurrentProcessId@kernel32.dll stdcall';
procedure RcExitProcess(Code: Cardinal);
  external 'ExitProcess@kernel32.dll stdcall';

// For the uninstall window's copy in an all-users uninstall (RcAdminCopyDir).
// Setup is a 32-bit program: a pointer fits a Cardinal.
type
  TRcSecurityAttributes = record
    nLength: Cardinal;
    lpSecurityDescriptor: Cardinal;
    bInheritHandle: Cardinal;
  end;

function RcSddlToDescriptor(Sddl: String; Revision: Cardinal; var Descriptor: Cardinal;
  SizeOut: Cardinal): Boolean;
  external 'ConvertStringSecurityDescriptorToSecurityDescriptorW@advapi32.dll stdcall';
function RcCreateDirectory(Path: String; var Attributes: TRcSecurityAttributes): Boolean;
  external 'CreateDirectoryW@kernel32.dll stdcall';
function RcLocalFree(Mem: Cardinal): Cardinal;
  external 'LocalFree@kernel32.dll stdcall';
function RcTickCount: Cardinal;
  external 'GetTickCount@kernel32.dll stdcall';

// For the old-folder sweep: directory attributes, owner and access list read
// through a handle that does not follow a link.
type
  TRcFileTime = record
    Low: Cardinal;
    High: Cardinal;
  end;

  TRcFileInfo = record
    Attributes: Cardinal;
    CreationTime, LastAccessTime, LastWriteTime: TRcFileTime;
    VolumeSerial, SizeHigh, SizeLow, Links, IndexHigh, IndexLow: Cardinal;
  end;

function RcGetFileInformationByHandle(Handle: Cardinal; var Info: TRcFileInfo): Boolean;
  external 'GetFileInformationByHandle@kernel32.dll stdcall delayload';
function RcCreateFile(Name: String; Access, Share, Security, Disposition, Flags,
  Template: Cardinal): Cardinal;
  external 'CreateFileW@kernel32.dll stdcall delayload';
function RcCloseHandle(Handle: Cardinal): Boolean;
  external 'CloseHandle@kernel32.dll stdcall delayload';
function RcGetSecurityInfo(Handle, ObjectType, SecurityInfo: Cardinal;
  Owner, Group, Dacl, Sacl: Cardinal; var Descriptor: Cardinal): Cardinal;
  external 'GetSecurityInfo@advapi32.dll stdcall delayload';
function RcDescriptorToSddl(Descriptor, Revision, Mask: Cardinal; var Sddl: Cardinal;
  SizeOut: Cardinal): Boolean;
  external 'ConvertSecurityDescriptorToStringSecurityDescriptorW@advapi32.dll stdcall delayload';
function RcCompareStringOrdinal(A: Cardinal; LenA: Integer; B: Cardinal;
  LenB: Integer; IgnoreCase: Integer): Integer;
  external 'CompareStringOrdinal@kernel32.dll stdcall delayload';
procedure RcGetSystemTimeAsFileTime(var Time: TRcFileTime);
  external 'GetSystemTimeAsFileTime@kernel32.dll stdcall delayload';

// Forward declarations: InitializeWizard references @OnConsentDeclineClick
// and @OnConsentAcceptClick to wire the consent-page buttons, but the
// procedure bodies live further down the file. Pascal Script requires
// declaration before use when taking a procedure address.
procedure OnConsentDeclineClick(Sender: TObject); forward;
procedure OnConsentAcceptClick(Sender: TObject); forward;

// ── Roll Call: command line and progress protocol ─────────────────────────

function RcParam(const Name: String): String;
var
  I: Integer;
  P, Prefix: String;
begin
  // The value of /NAME=value (quotes already removed by Inno), '' if absent.
  Result := '';
  Prefix := '/' + Uppercase(Name) + '=';
  for I := 1 to ParamCount do
  begin
    P := ParamStr(I);
    if Pos(Prefix, Uppercase(P)) = 1 then
    begin
      Result := Copy(P, Length(Prefix) + 1, Length(P));
      Exit;
    end;
  end;
end;

function RcFlag(const Name: String): Boolean;
var
  I: Integer;
  U, P: String;
begin
  // True when /NAME or /NAME=... is on the command line.
  Result := False;
  U := '/' + Uppercase(Name);
  for I := 1 to ParamCount do
  begin
    P := Uppercase(ParamStr(I));
    if (P = U) or (Pos(U + '=', P) = 1) then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

// A folder that only SYSTEM and administrators can change (other users may
// read and run), made in one step with those rights: there is no moment
// when it has the rights of its parent. Its owner is named too (O:BA): an
// owner can always change the rights, and an elevated token may make the
// user the owner by default. False if it cannot be made or the name is
// taken: an existing folder is never used.
function RcMakeAdminOnlyDir(const Path: String): Boolean;
var
  Attributes: TRcSecurityAttributes;
  Descriptor: Cardinal;
begin
  Result := False;
  Descriptor := 0;
  if not RcSddlToDescriptor(RC_ADMIN_ONLY,
                            1, Descriptor, 0) then
    Exit;
  try
    Attributes.nLength := 12;
    Attributes.lpSecurityDescriptor := Descriptor;
    Attributes.bInheritHandle := 0;
    Result := RcCreateDirectory(Path, Attributes);
  finally
    RcLocalFree(Descriptor);
  end;
end;

// A new admin-only folder under {win}\Temp named Prefix + a unique part,
// where other users may add files but cannot rename or delete what is not
// theirs. Not %TEMP%: the user has full rights there, so a program of theirs
// could move the folder away and put its own in its place. '' when none
// could be made.
function RcNewAdminOnlyDir(const Prefix: String): String;
var
  Base, Dest: String;
  I: Integer;
begin
  Result := '';
  Base := ExpandConstant('{win}') + '\Temp\' + Prefix +
    IntToStr(RcGetCurrentProcessId) + '-' + IntToStr(RcTickCount);
  for I := 1 to 20 do
  begin
    Dest := Base + '-' + IntToStr(I);
    if RcMakeAdminOnlyDir(Dest) then
    begin
      Result := Dest;
      Exit;
    end;
  end;
end;

// Where an all-users uninstall copies the window it runs as administrator:
// a program of the user's could otherwise put a DLL into the copy before
// the window starts.
function RcAdminCopyDir: String;
begin
  Result := RcNewAdminOnlyDir('ttmt-rollcall-uninstall-');
end;

// True for Len lower-case hex digits.
function RcIsHex(const Value: String; const Len: Integer): Boolean;
var
  I: Integer;
begin
  Result := False;
  if Length(Value) <> Len then Exit;
  for I := 1 to Len do
    if Pos(Value[I], '0123456789abcdef') = 0 then Exit;
  Result := True;
end;

// Setup as administrator writes its progress lines only in a folder it
// makes itself: {win}\Temp\ttmt-rollcall-run-<id>, admin-only. The window
// names the id (/RCRUN=, 32 hex digits) and reads the folder once it sees
// the owner and protected DACL match. '' when the id is not one or the folder cannot
// be made (the name is taken): Setup then writes nothing and exits with
// RC_EXIT_NO_RUN_DIR.
function RcAdminRunFile: String;
var
  Id, Dir: String;
begin
  Result := '';
  Id := RcParam('RCRUN');
  if not RcIsHex(Id, 32) then Exit;
  Dir := ExpandConstant('{win}') + '\Temp\ttmt-rollcall-run-' + Id;
  if RcMakeAdminOnlyDir(Dir) then
    Result := Dir + '\progress.txt';
end;

// Compare the owner and complete DACL, including the protection flag.
// Format both with the same Windows API so equivalent masks have the same
// spelling. No grant, inherited or explicit, may be added.
function RcSameAdminSecurity(const Actual: Cardinal): Boolean;
var
  Expected, Wanted, Got: Cardinal;
begin
  Result := False;
  if not RcSddlToDescriptor(RC_ADMIN_ONLY, 1, Expected, 0) then Exit;
  try
    if not RcDescriptorToSddl(Expected, 1, RC_OWNER_DACL, Wanted, 0) then Exit;
    try
      if not RcDescriptorToSddl(Actual, 1, RC_OWNER_DACL, Got, 0) then Exit;
      try
        Result := RcCompareStringOrdinal(Wanted, -1, Got, -1, 0) = 2;
      finally
        RcLocalFree(Got);
      end;
    finally
      RcLocalFree(Wanted);
    end;
  finally
    RcLocalFree(Expected);
  end;
end;

// Match Machine.admin_made_dir. Check attributes and security on the same
// handle. An owner alone says nothing about who can rename the directory.
function RcAdminOwned(const Path: String): Boolean;
var
  Handle, Descriptor: Cardinal;
  Info: TRcFileInfo;
  Name, Prefix: String;
  I: Integer;
begin
  Result := False;
  if ExtractFileDir(Path) <> ExpandConstant('{win}') + '\Temp' then Exit;
  Name := ExtractFileName(Path);
  Prefix := 'ttmt-rollcall-run-';
  if Pos(Prefix, Name) <> 1 then Prefix := 'ttmt-rollcall-log-';
  if (Pos(Prefix, Name) <> 1) or (Length(Name) <= Length(Prefix)) then Exit;
  for I := Length(Prefix) + 1 to Length(Name) do
    if Pos(Name[I], 'abcdefghijklmnopqrstuvwxyz0123456789-') = 0 then Exit;

  // READ_CONTROL + FILE_READ_ATTRIBUTES, BACKUP_SEMANTICS + OPEN_REPARSE_POINT.
  Handle := RcCreateFile(Path, $20080, 7, 0, 3, $02200000, 0);
  if Handle = $FFFFFFFF then Exit;
  try
    if not RcGetFileInformationByHandle(Handle, Info) then Exit;
    if ((Info.Attributes and FILE_ATTRIBUTE_DIRECTORY) = 0) or
       ((Info.Attributes and $400) <> 0) then Exit;
    if RcGetSecurityInfo(Handle, 1, RC_OWNER_DACL, 0, 0, 0, 0, Descriptor) <> 0 then Exit;
    try
      Result := RcSameAdminSecurity(Descriptor);
    finally
      RcLocalFree(Descriptor);
    end;
  finally
    RcCloseHandle(Handle);
  end;
end;

// Our admin-only folders outlive the run that made them (the window reads
// Setup's last lines after Setup has exited). A run as administrator removes
// those over a day old: only our protected folders, only the files
// our runs put there, then the folder if it is empty.
procedure RcSweepOldAdminDirs(const Prefix: String);
var
  FindRec: TFindRec;
  Base, Dir: String;
  NowTime: TRcFileTime;
begin
  RcGetSystemTimeAsFileTime(NowTime);
  Base := ExpandConstant('{win}') + '\Temp\';
  if not FindFirst(Base + Prefix + '*', FindRec) then Exit;
  try
    repeat
      // A day is 864e9 units of 100 ns: about 201 of the high word.
      if ((FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) and
         ((FindRec.Attributes and $400) = 0) and
         (NowTime.High > FindRec.LastWriteTime.dwHighDateTime) and
         (NowTime.High - FindRec.LastWriteTime.dwHighDateTime > 202) then
      begin
        Dir := Base + FindRec.Name;
        if RcAdminOwned(Dir) then
        begin
          DeleteFile(Dir + '\progress.txt');
          DeleteFile(Dir + '\progress.txt.pause');
          DeleteFile(Dir + '\progress.txt.cancel');
          DeleteFile(Dir + '\setup.log');
          DeleteFile(Dir + '\rollcall.log');
          if RemoveDir(Dir) then
            Log('[RollCall] removed an old folder: ' + Dir);
        end;
      end;
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

procedure RcSweepOldAdminFolders;
begin
  if not IsAdmin then Exit;
  try
    RcSweepOldAdminDirs('ttmt-rollcall-run-');
    RcSweepOldAdminDirs('ttmt-rollcall-log-');
  except
    Log('[RollCall] old folder cleanup failed, continuing');
  end;
end;

function RcBool(const B: Boolean): String;
begin
  if B then Result := 'yes' else Result := 'no';
end;

procedure RcLine(const S: String);
var
  A: TArrayOfString;
  Tries: Integer;
begin
  // One event per line, appended. The window reads the file while Setup
  // writes it, and Inno opens it exclusively, so a write can meet a read:
  // retry for about a second rather than lose the line.
  Log('[RollCall] ' + S);
  if RcProgressFile = '' then Exit;
  SetArrayLength(A, 1);
  A[0] := S;
  for Tries := 1 to 50 do
  begin
    if SaveStringsToUTF8FileWithoutBOM(RcProgressFile, A, True) then Exit;
    Sleep(20);
  end;
  Log('[RollCall] could not write the progress line above');
end;

function RcWindowRun: Boolean;
begin
  Result := RcProgressFile <> '';
end;

function RcNotWindowRun: Boolean;
begin
  Result := RcProgressFile = '';
end;

function RcCancelRequested: Boolean;
begin
  Result := (RcRequestFile <> '') and FileExists(RcRequestFile + '.cancel');
end;

procedure RcHoldWhilePaused;
var
  Announced: Boolean;
begin
  // The window shows "Stop installing?": hold here until it answers.
  if RcProgressFile = '' then Exit;
  Announced := False;
  while FileExists(RcRequestFile + '.pause') and (not RcCancelRequested) do
  begin
    if not Announced then
    begin
      RcLine('paused');
      Announced := True;
    end;
    Sleep(100);
  end;
  if Announced and (not RcCancelRequested) then
    RcLine('resumed');
end;

procedure RcCheckpoint(const Where: String);
begin
  // Only called where an exception stops the install AND rolls it back:
  // RcFileDestDir (see [InstallDelete]) and CurStepChanged(ssInstall).
  RcHoldWhilePaused;
  if RcCancelRequested then
  begin
    RcLine('cancelled ' + Where);
    RaiseException('Stopped from the install window (' + Where + ').');
  end;
end;

procedure RcEnterStep(const N: Integer);
begin
  if N > RcStep then
  begin
    RcStep := N;
    RcLine('step ' + IntToStr(N));
  end;
end;

// ── Roll Call: the previous version, kept until the new one is in ─────────

function RcIsOurInstallDir(const Dir: String): Boolean;
begin
  Result := (Length(Dir) > 3) and
    FileExists(AddBackslash(Dir) + 'ToonTownMultiTool.exe') and
    FileExists(AddBackslash(Dir) + 'unins000.dat');
end;

function RcRenameWithRetries(const OldName, NewName: String; const Tries: Integer): Boolean;
var
  I: Integer;
begin
  // A scanner opening a file inside the folder blocks a rename for a moment.
  Result := False;
  for I := 1 to Tries do
  begin
    if RenameFile(OldName, NewName) then
    begin
      Result := True;
      Exit;
    end;
    Sleep(250);
  end;
end;

procedure RcSaveRegistry;
var
  Value: Cardinal;
begin
  // Rolling back the new version's [Registry] entries deletes these values;
  // the restore writes the previous ones back.
  RcSavedRegValid := RegQueryStringValue(HKA, 'Software\flossbud\{#MyAppName}', 'AppVersion', RcSavedVersion);
  if RegQueryDWordValue(HKA, 'Software\flossbud\{#MyAppName}', 'BuildNumber', Value) then
    RcSavedBuild := Value
  else
    RcSavedBuild := 0;
end;

procedure RcRestoreRegistry;
begin
  if not RcSavedRegValid then Exit;
  RegWriteStringValue(HKA, 'Software\flossbud\{#MyAppName}', 'AppVersion', RcSavedVersion);
  if RcSavedBuild > 0 then
    RegWriteDWordValue(HKA, 'Software\flossbud\{#MyAppName}', 'BuildNumber', RcSavedBuild);
end;

procedure RcMoveAside;
var
  Trash, Backup: String;
begin
  // Window-driven run, just before any folder or file is touched: move the
  // installed version out of the way in one rename. If the run fails or is
  // stopped, DeinitializeSetup renames it back; if it succeeds, ssPostInstall
  // deletes it. The rename either moves the whole install or nothing, and a
  // folder with a file in use cannot be renamed, so a failure here stops the
  // run (at the first file, RcFileDestDir) before anything changed.
  RcAppDir := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  Backup := RcAppDir + RC_BACKUP_SUFFIX;
  Trash := RcAppDir + RC_TRASH_SUFFIX;
  if DirExists(Trash) then
    DelTree(Trash, True, True, True);
  if DirExists(Backup) then
  begin
    // An earlier window-driven run never finished (Setup was killed between
    // the move and the restore): the backup is the last complete install and
    // what is in {app} is half of a new one. Keep the backup as this run's.
    RcLine('heal ' + Backup);
    RcSaveRegistry;
    if DirExists(RcAppDir) then
    begin
      if not RcRenameWithRetries(RcAppDir, Trash, 20) then
      begin
        RcLine('error backup in-use ' + RcAppDir);
        RcBackupFailed := True;
        Exit;
      end;
      DelTree(Trash, True, True, True);
    end;
    RcBackupDir := Backup;
    RcLine('backup ok ' + Backup);
    Exit;
  end;
  if not RcIsOurInstallDir(RcAppDir) then
  begin
    // A fresh install (or a folder that is not an install of ours, which is
    // never moved): Inno's own rollback removes whatever a failed run copied.
    RcLine('backup none');
    Exit;
  end;
  RcSaveRegistry;
  if not RcRenameWithRetries(RcAppDir, Backup, 20) then
  begin
    RcLine('error backup in-use ' + RcAppDir);
    RcBackupFailed := True;
    Exit;
  end;
  RcBackupDir := Backup;
  RcLine('backup ok ' + Backup);
end;

procedure RcRestoreBackup;
var
  Trash: String;
  I: Integer;
  Ok: Boolean;
begin
  // The run failed or was stopped after the move: put the previous version
  // back. Inno's rollback has already removed what this run copied.
  Trash := RcAppDir + RC_TRASH_SUFFIX;
  Ok := False;
  for I := 1 to 40 do
  begin
    if DirExists(Trash) then
      DelTree(Trash, True, True, True);
    if DirExists(RcAppDir) then
      RenameFile(RcAppDir, Trash);
    if (not DirExists(RcAppDir)) and RenameFile(RcBackupDir, RcAppDir) then
    begin
      Ok := True;
      Break;
    end;
    Sleep(250);
  end;
  if Ok then
  begin
    RcRestoreRegistry;
    RcBackupDir := '';
    if DirExists(Trash) then
      DelTree(Trash, True, True, True);
    RcLine('restored ' + RcAppDir);
  end
  else
    // The next Setup run heals it (RcMoveAside); the window says so.
    RcLine('error restore ' + RcBackupDir);
end;

function RcIsPayloadName(const Name: String): Boolean;
var
  L: String;
begin
  L := Lowercase(Name);
  Result := (L = 'toontownmultitool.exe') or (L = '_internal') or (L = 'rollcall') or
    (L = '.beta_flavor') or (Pos('unins', L) = 1);
end;

procedure RcDropBackup;
var
  Trash: String;
  FindRec: TFindRec;
begin
  // Success. Rename first (one step), so a backup that is still there on a
  // later run always means "that run did not finish".
  Trash := RcAppDir + RC_TRASH_SUFFIX;
  if DirExists(Trash) then
    DelTree(Trash, True, True, True);
  if not RcRenameWithRetries(RcBackupDir, Trash, 8) then
  begin
    RcLine('warning backup-kept ' + RcBackupDir);
    Exit;
  end;
  RcBackupDir := '';
  // Anything at the top level that is not the app's (something the player
  // put there) comes back.
  if FindFirst(Trash + '\*', FindRec) then
  begin
    try
      repeat
        if (FindRec.Name <> '.') and (FindRec.Name <> '..') and
           (not RcIsPayloadName(FindRec.Name)) and
           (not FileOrDirExists(RcAppDir + '\' + FindRec.Name)) then
          RenameFile(Trash + '\' + FindRec.Name, RcAppDir + '\' + FindRec.Name);
      until not FindNext(FindRec);
    finally
      FindClose(FindRec);
    end;
  end;
  DelTree(Trash, True, True, True);
end;

procedure RcSweepShortcuts;
var
  Group: String;
begin
  // The window's switches are the truth: a shortcut an older install made
  // goes when its switch is off.
  if not WizardIsTaskSelected('desktopicon') then
    DeleteFile(ExpandConstant('{autodesktop}\{#MyAppName}.lnk'));
  if not WizardIsTaskSelected('startmenuicon') then
  begin
    Group := ExpandConstant('{group}');
    DeleteFile(Group + '\{#MyAppName}.lnk');
    DeleteFile(Group + '\Uninstall {#MyAppName}.lnk');
    RemoveDir(Group);
  end;
end;

// ── Roll Call: hooks Inno calls during the install ────────────────────────

function RcBeforeFiles: Boolean;
begin
  // [InstallDelete] Check: after the Restart Manager, before CreateDirs.
  // Never raises (a Check cannot stop the run); RcFileDestDir does.
  Result := False;
  if RcHookDone then Exit;
  RcHookDone := True;
  if RcProgressFile = '' then Exit;
  RcHoldWhilePaused;
  if RcCancelRequested then Exit;
  RcMoveAside;
end;

procedure RcFileStarting;
begin
  // [Files] BeforeInstall, once per file, just before RcFileDestDir. It only
  // marks the step: Inno swallows exceptions raised here.
  if not RcCopying then
  begin
    RcCopying := True;
    if RcProgressFile <> '' then
      RcEnterStep(1);
  end;
end;

function RcFileDestDir(Param: String): String;
begin
  // [Files] DestDir, expanded once per file while it is copied (and also
  // while the Restart Manager lists the files, before RcCopying is set).
  // Raising here is a file error: the run stops and is rolled back.
  if (RcProgressFile <> '') and RcCopying then
  begin
    if RcBackupFailed then
    begin
      RcBackupFailed := False;
      RaiseException('The install folder is in use; nothing was changed.');
    end;
    RcCheckpoint('copying');
#if RollcallTestArgs == "1"
    if RcTestFailNow then
    begin
      RcTestFailNow := False;
      RcTestFailAt := -1;
      RcLine('error test-failure');
      RaiseException('Simulated failure (/RCTESTFAIL) for a test run.');
    end;
#endif
  end;
  Result := ExpandConstant('{app}');
end;

function RcShortcutsCheckpoint: Boolean;
begin
  // [Icons] and [Registry] Check: the files are in. Past the last file a
  // run can no longer be stopped from here (a Check cannot), so a stop asked
  // for now is honoured by the window after Setup ends (fresh install: it
  // runs the uninstaller). A pause still holds.
  Result := True;
  if RcProgressFile = '' then Exit;
  RcEnterStep(2);
  RcHoldWhilePaused;
end;

procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
var
  Permille: Integer;
begin
  if (RcProgressFile = '') or (MaxProgress <= 0) then Exit;
  Permille := Round((CurProgress * 1.0) / MaxProgress * 1000);
#if RollcallTestArgs == "1"
  if (RcTestFailAt >= 0) and (Permille >= RcTestFailAt) then
    RcTestFailNow := True;
#endif
  if Permille >= RcLastPermille + 5 then
  begin
    RcLastPermille := Permille;
    RcLine('progress ' + IntToStr(Permille));
  end;
  // Exceptions here are swallowed by Inno: hold for a pause, never stop.
  RcHoldWhilePaused;
end;

// ── Roll Call: handing the double-click to the window ─────────────────────

function RcTempDir: String;
begin
  // The player's %TEMP%, which their programs can point anywhere: never for
  // a run as administrator (see the rule at the top).
  if IsAdmin then
    RaiseException('RcTempDir: not for a run as administrator');
  Result := RemoveBackslashUnlessRoot(GetEnv('TEMP'));
  if Result = '' then
    Result := RemoveBackslashUnlessRoot(ExpandConstant('{tmp}'));
end;

function RcFlavorArgs: String;
begin
  Result :=
    ' --app-name ' + AddQuotes('{#MyAppName}') +
    ' --app-version ' + AddQuotes('{#MyAppVersion}') +
    ' --build {#MyBuildNumber}' +
    ' --app-id ' + AddQuotes('{#MyAppId}') +
    ' --config-dir-name {#ConfigDirName}' +
    ' --channel {#MyAppFlavor}' +
    ' --payload-bytes {#MyPayloadBytes}';
end;

function RcWindowLog: String;
var
  Dir: String;
begin
  if IsAdmin then
  begin
    // Never %TEMP% or /RCLOG: an admin-only folder of our own, made once.
    // The elevated uninstall window and its cleaner append to it too.
    if not RcAdminLogTried then
    begin
      RcAdminLogTried := True;
      Dir := RcNewAdminOnlyDir('ttmt-rollcall-log-');
      if Dir <> '' then
        RcAdminLog := Dir + '\rollcall.log';
    end;
    Result := RcAdminLog;
    Exit;
  end;
  Result := RcParam('RCLOG');
  if Result = '' then
    Result := RcTempDir + '\ttmt-rollcall.log';
end;

procedure RcStampWindowLog(const S: String);
var
  A: TArrayOfString;
begin
  Log('[RollCall] ' + S);
  SetArrayLength(A, 1);
  A[0] := '[RollCall] ' + S;
  if RcWindowLog <> '' then
    SaveStringsToUTF8FileWithoutBOM(RcWindowLog, A, True);
end;

procedure RcCleanTempAndExit(const Code: Integer);
begin
  // InitializeSetup can only say "abort" (exit code 1). The double-click and
  // the all-users re-run pass on the exit code of the run that did the work.
  // Setup's own cleanup does not run after ExitProcess: remove {tmp} here.
  DelTree(ExpandConstant('{tmp}'), True, True, True);
  RcExitProcess(Code);
end;

// True for 64 lower-case hex digits: the installer's SHA-256 as the app
// passes it (/RCSHA256=). Anything else is not handed on to the window.
function RcIsSha256(const Value: String): Boolean;
begin
  Result := RcIsHex(Value, 64);
end;

// Only the desktop-test binaries accept automation switches. An elevated
// run reconstructs the exact path-free switches the tests use. No arbitrary
// tail, no second --uninstaller, --app-dir, --self-dir, --log or --shots.
function RcTestArguments: String;
#if RollcallTestArgs == "1"
var
  Raw: String;
#endif
begin
  Result := '';
#if RollcallTestArgs == "1"
  Raw := RcParam('RCARGS');
  if not IsAdmin then
  begin
    if Raw <> '' then Result := ' ' + Raw;
  end
  else if Raw = '--auto' then
    Result := ' --auto'
  else if Raw = '--auto --test-fail-at 500' then
    Result := ' --auto --test-fail-at 500'
  else if Raw = '--auto --test-cancel-at 300' then
    Result := ' --auto --test-cancel-at 300';
#endif
end;

function RcRunWindow(const Mode, ReadyFile: String; var Code: Integer): Boolean;
var
  Exe, Dir, Params: String;
begin
  // True when the window ran (whatever it decided). False when it could not
  // start, and Setup carries on without it.
  Result := False;
  Code := 0;
#ifdef HaveRollcall
  try
    ExtractTemporaryFiles('{tmp}\rollcall\*');
  except
    RcStampWindowLog('setup could not unpack the window: ' + GetExceptionMessage);
    Exit;
  end;
#endif
  Dir := ExpandConstant('{tmp}\rollcall');
  Exe := Dir + '\{#RollcallExe}';
  if not FileExists(Exe) then
  begin
    RcStampWindowLog('{#BuildKind} {#MyAppVersion} build {#MyBuildNumber}: no window in this Setup (rollcall {#RollcallState})');
    Exit;
  end;
  Params := '--mode ' + Mode +
    ' --setup ' + AddQuotes(ExpandConstant('{srcexe}')) + RcFlavorArgs;
  // The window runs as the player: started as administrator, Setup gives it
  // no log of its own (it keeps one at its level) and, with none from the
  // app, no ready file.
  if not IsAdmin then
    Params := Params + ' --log ' + AddQuotes(RcWindowLog);
  if (ReadyFile <> '') and (not IsAdmin) then
    Params := Params + ' --ready-file ' + AddQuotes(ReadyFile);
  if Mode = 'update' then
  begin
    Params := Params + ' --app-pid ' + IntToStr(StrToIntDef(RcParam('RCPID'), 0));
    if not IsAdmin then
      Params := Params + ' --from-version ' + AddQuotes(RcParam('RCFROM'));
    // The window checks Setup against it and holds the file before it
    // starts it (an all-users Setup asks for administrator).
    if RcIsSha256(RcParam('RCSHA256')) then
      Params := Params + ' --sha256 ' + RcParam('RCSHA256');
  end;
  Params := Params + RcTestArguments;
  RcStampWindowLog('{#BuildKind} {#MyAppVersion} build {#MyBuildNumber} flavor={#MyAppFlavor}: starting the ' + Mode + ' window');
  if not ExecAsOriginalUser(Exe, Params, Dir, SW_SHOWNORMAL, ewWaitUntilTerminated, Code) then
  begin
    RcStampWindowLog('setup could not start the window: ' + SysErrorMessage(Code));
    Exit;
  end;
  RcStampWindowLog('setup: the ' + Mode + ' window exited with ' + IntToStr(Code));
  if Code = RC_EXIT_NO_WINDOW then Exit;
  // A crash (an NTSTATUS, not one of the window's own codes) before the
  // window was ever up is a window that could not start.
  if ((Code < 0) or (Code > 255)) and (not FileExists(ReadyFile)) then Exit;
  Result := True;
end;

// ── Roll Call: install mode for a run that did not choose one ─────────────

function RcExistingInstallAt(const RootKey: Integer): Boolean;
begin
  Result := RegKeyExists(RootKey,
    'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#MyAppId}_is1');
end;

function RcNeedsAllUsersRespawn: Boolean;
begin
  // What UsePreviousPrivileges did while the mode dialog was allowed: an
  // existing all-users install (and no per-user one) is updated in place.
  Result := (not IsAdminInstallMode) and (not RcFlag('ALLUSERS')) and
    (not RcFlag('CURRENTUSER')) and RcExistingInstallAt(HKLM) and
    (not RcExistingInstallAt(HKCU));
end;

procedure RcRespawnAllUsers;
var
  I, Code: Integer;
  P, Params: String;
begin
  Params := '';
  for I := 1 to ParamCount do
  begin
    P := ParamStr(I);
    // The all-users run is elevated: Inno would open a /LOG path before any
    // of our code runs, so it gets none (see the rule at the top).
    if (P = '/LOG') or (Pos('/LOG=', Uppercase(P)) = 1) then
      Continue;
    Params := Params + AddQuotes(P) + ' ';
  end;
  Params := Params + '/ALLUSERS';
  Log('[RollCall] the existing install is for all users: running Setup again with ' + Params);
  if not Exec(ExpandConstant('{srcexe}'), Params, '', SW_SHOWNORMAL, ewWaitUntilTerminated, Code) then
  begin
    Log('[RollCall] could not run Setup again: ' + SysErrorMessage(Code));
    Code := 1;
  end;
  Log('[RollCall] the all-users run exited with ' + IntToStr(Code));
  RcCleanTempAndExit(Code);
end;

// ── Existing wizard helpers ───────────────────────────────────────────────

function CheckUpdatesFlag(Param: String): String;
begin
  if WizardIsTaskSelected('checkupdates') then
    Result := '1'
  else
    Result := '0';
end;

function KeepAliveFlag(Param: String): String;
begin
  if WizardIsTaskSelected('keepalive') then
    Result := '1'
  else
    Result := '0';
end;

function WantSilentRelaunch(): Boolean;
begin
  // The in-app updater runs Setup with /SILENT /RELAUNCH=1 and quits the
  // running app itself, so the Restart Manager has nothing to relaunch
  // (RestartApplications=no). Reopen the freshly-installed app exactly once,
  // and only when the updater asked for it. Never relaunches for an admin's own
  // silent deployment, and never double-launches alongside the interactive
  // postinstall checkbox.
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;

function IsUpgrade(): Boolean;
var
  KeyPath: String;
begin
  KeyPath := 'Software\Microsoft\Windows\CurrentVersion\Uninstall\' + '{#MyAppId}' + '_is1';
  Result := RegKeyExists(HKLM, KeyPath) or RegKeyExists(HKCU, KeyPath);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  if (PageID = KeepAliveConsentPage.ID) then
    // A silent install (the in-app updater runs Setup with /SILENT) cannot
    // collect interactive consent, and this page hides Next in CurPageChanged
    // which would strand Inno's silent page driver. Always skip it silently.
    // Inno's UsePreviousTasks default can restore 'keepalive' as selected on a
    // silent upgrade, so the keepalive check alone is not enough to skip it.
    // The user's existing in-app Keep-Alive choice is left untouched either way
    // (installer_merge never strips an existing consent marker).
    Result := WizardSilent or (not WizardIsTaskSelected('keepalive'))
  else
    Result := False;
end;

function GetInstalledBuildNumber(): Integer;
var
  Value: Cardinal;
begin
  Result := 0;
  if RegQueryDWordValue(HKA, 'Software\flossbud\{#MyAppName}', 'BuildNumber', Value) then
    Result := Integer(Value);
end;

function GetInstalledAppVersion(): String;
var
  Value: String;
begin
  Result := '';
  RegQueryStringValue(HKA, 'Software\flossbud\{#MyAppName}', 'AppVersion', Value);
  Result := Value;
end;

function ConfirmDowngrade(): Boolean;
var
  InstalledBuild: Integer;
  IncomingBuild: Integer;
  Msg: String;
begin
  Result := True;
  if not IsUpgrade() then Exit;
  InstalledBuild := GetInstalledBuildNumber();
  IncomingBuild := StrToIntDef('{#MyBuildNumber}', 0);
  if (InstalledBuild > 0) and (IncomingBuild > 0) and (IncomingBuild <= InstalledBuild) then
  begin
    Msg :=
      'You already have ' + GetInstalledAppVersion() + ' (build ' + IntToStr(InstalledBuild) + ') installed.' + #13#10 + #13#10 +
      'Install ' + '{#MyAppVersion}' + ' (build ' + IntToStr(IncomingBuild) + ') anyway?';
    Result := (MsgBox(Msg, mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES);
  end;
end;

function InitializeSetup(): Boolean;
var
  Code: Integer;
  Mode, ReadyFile: String;
  A: TArrayOfString;
begin
#if RollcallTestArgs == "1"
  Log('[Setup] test arguments compiled in');
  RcTestFailAt := StrToIntDef(RcParam('RCTESTFAIL'), -1);
#endif
  RcRequestFile := RcParam('RCPROGRESS');
  RcProgressFile := RcRequestFile;
  RcStep := -1;
  RcLastPermille := -1000;
  Log('[RollCall] {#BuildKind} {#MyAppVersion} build {#MyBuildNumber} flavor={#MyAppFlavor} rollcall={#RollcallState}' +
    ' silent=' + RcBool(WizardSilent) + ' admin-mode=' + RcBool(IsAdminInstallMode) +
    ' window-run=' + RcBool(RcProgressFile <> '') + ' elevated=' + RcBool(IsAdmin));
  RcSweepOldAdminFolders;
  if (RcRequestFile <> '') and IsAdmin then
  begin
    RcProgressFile := RcAdminRunFile;
    if RcProgressFile = '' then
    begin
      Log('[RollCall] runs as administrator and could not make its run folder: nothing started');
      RcCleanTempAndExit(RC_EXIT_NO_RUN_DIR);
    end;
    Log('[RollCall] progress in ' + RcProgressFile);
  end;

  if WizardSilent then
  begin
    if RcProgressFile <> '' then
    begin
      // The window's own run: it chose the mode, the folder and the tasks,
      // and it already asked about anything worth asking.
      RcLine('hello ' + IntToStr(RcGetCurrentProcessId) + ' {#MyAppVersion} {#MyBuildNumber} ' +
        RcBool(IsAdminInstallMode));
      if RcCancelRequested then
      begin
        RcLine('cancelled starting');
        Result := False;
        Exit;
      end;
#ifdef UpdaterBuild
      if not IsUpgrade() then
      begin
        RcLine('error not-installed');
        Result := False;
        Exit;
      end;
#endif
      RcEnterStep(0);
      Result := True;
      Exit;
    end;
#ifdef UpdaterBuild
    if not IsUpgrade() then
    begin
      Log('[RollCall] the updater never installs fresh: no install found');
      Result := False;
      Exit;
    end;
#endif
    if RcNeedsAllUsersRespawn then
      RcRespawnAllUsers;
    Result := ConfirmDowngrade();
    Exit;
  end;

  // Double-click: hand over to the window.
  if not RcFlag('RCWIZARD') then
  begin
    Mode := Lowercase(RcParam('RCMODE'));
    if Mode <> 'update' then
      Mode := 'install';
#ifdef UpdaterBuild
    Mode := 'glowup';
#endif
    // An elevated run has no ready file, even when the caller names one.
    ReadyFile := '';
    if not IsAdmin then ReadyFile := RcParam('RCREADY');
    if (ReadyFile = '') and (not IsAdmin) then
      ReadyFile := RcTempDir + '\ttmt-rollcall-ready-' + IntToStr(RcGetCurrentProcessId) + '.txt';
    if RcRunWindow(Mode, ReadyFile, Code) then
    begin
      if (Mode <> 'update') and (not IsAdmin) then
        DeleteFile(ReadyFile);
      RcCleanTempAndExit(Code);
    end;
    if (Mode <> 'update') and (not IsAdmin) then
      DeleteFile(ReadyFile);
    if Mode = 'update' then
    begin
      // The app is waiting for the window. Tell it there is none (it keeps
      // running and falls back to its old silent update); never show the
      // wizard over a running app. As administrator it is not told: it
      // sees Setup exit without a window.
      if not IsAdmin then
      begin
        SetArrayLength(A, 1);
        A[0] := 'no-window';
        SaveStringsToUTF8FileWithoutBOM(ReadyFile, A, False);
      end;
      RcCleanTempAndExit(RC_EXIT_NO_WINDOW);
    end;
    RcStampWindowLog('setup: no window, showing the wizard');
  end;
#ifdef UpdaterBuild
  // No window (or /RCWIZARD): the wizard updates an existing install in
  // place; with none, README question 4's words in a message box.
  if not IsUpgrade() then
  begin
    RcStampWindowLog('updater: no install found; the updater never installs fresh');
    MsgBox('{#MyAppName} isn''t on this PC.' + #13#10 + #13#10 +
      'This updates an existing copy. Use the installer to set it up first.',
      mbInformation, MB_OK);
    Result := False;
    Exit;
  end;
#endif

  // The stock wizard.
  if RcNeedsAllUsersRespawn then
    RcRespawnAllUsers;
  Result := ConfirmDowngrade();
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if RcProgressFile = '' then Exit;
  if CurStep = ssInstall then
  begin
    // Abort here ends Setup before anything changed.
    RcHoldWhilePaused;
    if RcCancelRequested then
    begin
      RcLine('cancelled before-install');
      Abort;
    end;
  end
  else if CurStep = ssPostInstall then
  begin
    RcInstallSucceeded := True;
    RcSweepShortcuts;
    if RcBackupDir <> '' then
      RcDropBackup;
    RcLine('installed');
  end;
end;

procedure DeinitializeSetup();
begin
  if RcProgressFile = '' then Exit;
  if (RcBackupDir <> '') and (not RcInstallSucceeded) then
    RcRestoreBackup;
  RcLine('end');
end;

procedure InitializeWizard;
var
  TasksPage: TWizardPage;
  Anchor: Integer;
  I: Integer;
begin
  // Inno's [Tasks] section auto-generates a TasksList on wpSelectTasks.
  // We augment that page with our own labels — they sit in the same panel
  // and inherit the modern wizard styling automatically.
  TasksPage := PageFromID(wpSelectTasks);
  Anchor := WizardForm.TasksList.Top + WizardForm.TasksList.Height + ScaleY(8);

  // Keep-Alive short note (immediately under the Keep-Alive checkbox)
  KeepAliveShortNote := TLabel.Create(WizardForm);
  KeepAliveShortNote.Parent := TasksPage.Surface;
  KeepAliveShortNote.Left := ScaleX(28);
  KeepAliveShortNote.Top := Anchor;
  KeepAliveShortNote.Width := WizardForm.TasksList.Width - ScaleX(28);
  KeepAliveShortNote.AutoSize := False;
  KeepAliveShortNote.WordWrap := True;
  KeepAliveShortNote.Height := ScaleY(48);
  KeepAliveShortNote.Caption :=
    'Keep-Alive sends automated input to your game windows. Both TTR and CC ' +
    'Terms-of-Service warnings apply. Review the details on the next page ' +
    'if you enable this option.';

  // Updates explainer (under the Updates checkbox)
  UpdatesExplainer := TLabel.Create(WizardForm);
  UpdatesExplainer.Parent := TasksPage.Surface;
  UpdatesExplainer.Left := ScaleX(28);
  UpdatesExplainer.Top := KeepAliveShortNote.Top + KeepAliveShortNote.Height + ScaleY(8);
  UpdatesExplainer.Width := WizardForm.TasksList.Width - ScaleX(28);
  UpdatesExplainer.AutoSize := False;
  UpdatesExplainer.WordWrap := True;
  UpdatesExplainer.Height := ScaleY(32);
  UpdatesExplainer.Caption :=
    'The app will check GitHub for new releases when it launches. ' +
    'You''ll be asked before any update is downloaded or installed.';

  if IsUpgrade() then
  begin
    WizardForm.WelcomeLabel1.Caption := 'Upgrade ' + '{#MyAppName}';
    WizardForm.WelcomeLabel2.Caption :=
      'This wizard will upgrade ' + '{#MyAppName}' + ' to ' + '{#MyAppVersion}' +
      ' (build ' + '{#MyBuildNumber}' + ').' + #13#10 + #13#10 +
      'It is recommended that you close all other applications before continuing.';
  end;

  // ── Keep-Alive consent page ──────────────────────────────────────────────
  // Inserted after wpSelectTasks. Gated by ShouldSkipPage (added in Task 3).
  KeepAliveConsentPage := CreateCustomPage(
    wpSelectTasks,
    'Confirm Keep-Alive Opt-In',
    'Please read the disclaimer below before enabling Keep-Alive on first launch.'
  );

  // TODO: per the design spec, a warning icon (imageres.dll index 79 or a
  // bundled bitmap) should sit to the left of this heading. Deferred — the
  // bold heading + bold red TOS warning carry enough visual gravity for now.

  // Bold heading
  KeepAliveConsentHeading := TLabel.Create(WizardForm);
  KeepAliveConsentHeading.Parent := KeepAliveConsentPage.Surface;
  KeepAliveConsentHeading.Left := ScaleX(28);
  KeepAliveConsentHeading.Top := ScaleY(8);
  KeepAliveConsentHeading.Width := KeepAliveConsentPage.SurfaceWidth - ScaleX(56);
  KeepAliveConsentHeading.AutoSize := False;
  KeepAliveConsentHeading.Height := ScaleY(32);
  KeepAliveConsentHeading.Font.Style := [fsBold];
  KeepAliveConsentHeading.Font.Size := 14;
  KeepAliveConsentHeading.Caption := 'Keep-Alive uses automated input.';

  // Disclaimer paragraph (verbatim from the original inline label)
  KeepAliveConsentDisclaimer := TLabel.Create(WizardForm);
  KeepAliveConsentDisclaimer.Parent := KeepAliveConsentPage.Surface;
  KeepAliveConsentDisclaimer.Left := ScaleX(28);
  KeepAliveConsentDisclaimer.Top := KeepAliveConsentHeading.Top + KeepAliveConsentHeading.Height + ScaleY(8);
  KeepAliveConsentDisclaimer.Width := KeepAliveConsentPage.SurfaceWidth - ScaleX(56);
  KeepAliveConsentDisclaimer.AutoSize := False;
  KeepAliveConsentDisclaimer.WordWrap := True;
  KeepAliveConsentDisclaimer.Height := ScaleY(48);
  KeepAliveConsentDisclaimer.Caption :=
    'Keep-Alive sends a key to your game windows on a timer to prevent the AFK ' +
    'disconnect. This is input not produced by a live keystroke from you.';

  // TOS warning paragraph (verbatim, bold red)
  KeepAliveConsentTOS := TLabel.Create(WizardForm);
  KeepAliveConsentTOS.Parent := KeepAliveConsentPage.Surface;
  KeepAliveConsentTOS.Left := ScaleX(28);
  KeepAliveConsentTOS.Top := KeepAliveConsentDisclaimer.Top + KeepAliveConsentDisclaimer.Height + ScaleY(8);
  KeepAliveConsentTOS.Width := KeepAliveConsentPage.SurfaceWidth - ScaleX(56);
  KeepAliveConsentTOS.AutoSize := False;
  KeepAliveConsentTOS.WordWrap := True;
  KeepAliveConsentTOS.Height := ScaleY(80);
  KeepAliveConsentTOS.Font.Color := $002020D0;  // BGR: red emphasis
  KeepAliveConsentTOS.Font.Style := [fsBold];
  KeepAliveConsentTOS.Caption :=
    'Toontown Rewritten and Corporate Clash both prohibit input automation in ' +
    'their Terms of Service. Use is at your own risk and may result in action ' +
    'against your account. You can turn this off any time in Settings.';

  // Action prompt
  KeepAliveConsentPrompt := TLabel.Create(WizardForm);
  KeepAliveConsentPrompt.Parent := KeepAliveConsentPage.Surface;
  KeepAliveConsentPrompt.Left := ScaleX(28);
  KeepAliveConsentPrompt.Top := KeepAliveConsentTOS.Top + KeepAliveConsentTOS.Height + ScaleY(24);
  KeepAliveConsentPrompt.Width := KeepAliveConsentPage.SurfaceWidth - ScaleX(56);
  KeepAliveConsentPrompt.AutoSize := False;
  KeepAliveConsentPrompt.Height := ScaleY(24);
  KeepAliveConsentPrompt.Font.Style := [fsItalic];
  KeepAliveConsentPrompt.Caption := 'Choose one option below to continue.';

  // ── Locate keepalive in TasksList ────────────────────────────────────────
  // OnConsentDeclineClick will use this index to programmatically uncheck
  // the task. Substring match on the displayed caption text — if it fails
  // (e.g. the [Tasks] description changes upstream), Decline no-ops the
  // uncheck and the install log gets a warning so it surfaces in QA.
  KeepAliveTaskIndex := -1;
  for I := 0 to WizardForm.TasksList.Items.Count - 1 do
    if Pos('Keep-Alive', WizardForm.TasksList.ItemCaption[I]) > 0 then
    begin
      KeepAliveTaskIndex := I;
      Break;
    end;
  if KeepAliveTaskIndex < 0 then
    Log('WARNING: Keep-Alive task index not found in WizardForm.TasksList. ' +
        'Decline auto-uncheck will no-op.');

  // ── Consent-page action buttons ──────────────────────────────────────────
  // Parented to WizardForm (not a page surface) so they live alongside the
  // wizard's native Next/Back/Cancel button row. Visibility is toggled in
  // CurPageChanged (Task 5). OnClick is wired in Task 6.
  BtnConsentDecline := TButton.Create(WizardForm);
  BtnConsentDecline.Parent  := WizardForm;
  BtnConsentDecline.Caption := 'Decline';
  BtnConsentDecline.Default := True;
  BtnConsentDecline.Visible := False;
  BtnConsentDecline.Width   := ScaleX(80);
  BtnConsentDecline.OnClick := @OnConsentDeclineClick;

  BtnConsentAccept := TButton.Create(WizardForm);
  BtnConsentAccept.Parent  := WizardForm;
  BtnConsentAccept.Caption := 'I Accept and Enable Keep-Alive';
  BtnConsentAccept.Visible := False;
  BtnConsentAccept.Width   := ScaleX(220);
  BtnConsentAccept.OnClick := @OnConsentAcceptClick;
end;

procedure OnConsentDeclineClick(Sender: TObject);
begin
  if KeepAliveTaskIndex >= 0 then
    WizardForm.TasksList.Checked[KeepAliveTaskIndex] := False;
  // Advance via the wizard's standard Next-button click handler so all
  // existing hooks (validation, ShouldSkipPage on the next page, etc.) fire.
  WizardForm.NextButton.OnClick(WizardForm.NextButton);
end;

procedure OnConsentAcceptClick(Sender: TObject);
begin
  // Task stays checked. Just advance.
  WizardForm.NextButton.OnClick(WizardForm.NextButton);
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = KeepAliveConsentPage.ID) and (not WizardSilent) then
  begin
    // Hide the standard Next and reveal our two consent buttons positioned
    // to the left of the Cancel button. Guarded by `not WizardSilent` as
    // defense in depth: ShouldSkipPage already skips this page when silent, but
    // hiding Next under a silent driver would deadlock it (EAbort), so never do
    // it silently even if page routing changes later.
    WizardForm.NextButton.Visible := False;

    BtnConsentAccept.Top     := WizardForm.NextButton.Top;
    BtnConsentAccept.Height  := WizardForm.NextButton.Height;
    BtnConsentAccept.Left    :=
      WizardForm.CancelButton.Left - BtnConsentAccept.Width - ScaleX(8);
    BtnConsentAccept.Visible := True;

    BtnConsentDecline.Top     := WizardForm.NextButton.Top;
    BtnConsentDecline.Height  := WizardForm.NextButton.Height;
    BtnConsentDecline.Left    :=
      BtnConsentAccept.Left - BtnConsentDecline.Width - ScaleX(8);
    BtnConsentDecline.Visible := True;
  end
  else
  begin
    // Restore the standard Next on every other page; hide the consent buttons.
    WizardForm.NextButton.Visible := True;
    BtnConsentDecline.Visible     := False;
    BtnConsentAccept.Visible      := False;
  end;
end;

// ── Uninstall ─────────────────────────────────────────────────────────────

var
  ShouldPurgeUserData: Boolean;

function RcCopyTree(const Src, Dest: String): Boolean;
var
  FindRec: TFindRec;
  S, D: String;
begin
  Result := ForceDirectories(Dest);
  if not Result then Exit;
  if FindFirst(Src + '\*', FindRec) then
  begin
    try
      repeat
        if (FindRec.Name <> '.') and (FindRec.Name <> '..') then
        begin
          S := Src + '\' + FindRec.Name;
          D := Dest + '\' + FindRec.Name;
          if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
          begin
            if not RcCopyTree(S, D) then
              Result := False;
          end
          else if not CopyFile(S, D, False) then
            Result := False;
        end;
      until not FindNext(FindRec);
    finally
      FindClose(FindRec);
    end;
  end;
end;

function RcHandOverUninstall: Boolean;
var
  Src, Dest, Params: String;
  Code: Integer;
begin
  // The uninstall window runs from a copy outside {app} (which is about to
  // go) and starts this uninstaller again, silently. Not waited on: the
  // silent run must be able to delete this unins000.exe.
  Result := False;
  Src := ExpandConstant('{app}\rollcall');
  if not FileExists(Src + '\{#RollcallExe}') then
  begin
    Log('[RollCall] no uninstall window in ' + Src);
    Exit;
  end;
  if IsAdminInstallMode or IsAdmin then
  begin
    Dest := RcAdminCopyDir;
    if Dest = '' then
    begin
      Log('[RollCall] no admin-only folder for the uninstall window: the plain uninstall runs');
      Exit;
    end;
  end
  else
  begin
    Dest := RcTempDir + '\ttmt-rollcall-uninstall-' + IntToStr(RcGetCurrentProcessId);
    if DirExists(Dest) then
      DelTree(Dest, True, True, True);
  end;
  if not RcCopyTree(Src, Dest) then
  begin
    Log('[RollCall] could not copy the uninstall window to ' + Dest);
    DelTree(Dest, True, True, True);
    Exit;
  end;
  Params := '--mode uninstall' +
    ' --uninstaller ' + AddQuotes(ExpandConstant('{uninstallexe}')) +
    ' --app-dir ' + AddQuotes(RemoveBackslashUnlessRoot(ExpandConstant('{app}'))) +
    ' --self-dir ' + AddQuotes(Dest) +
    RcFlavorArgs;
  if IsAdminInstallMode then
    Params := Params + ' --uninstall-all-users';
  if RcWindowLog <> '' then
    Params := Params + ' --log ' + AddQuotes(RcWindowLog);
  Params := Params + RcTestArguments;
  RcStampWindowLog('uninstaller {#MyAppVersion} build {#MyBuildNumber}: starting the uninstall window');
  Result := Exec(Dest + '\{#RollcallExe}', Params, Dest, SW_SHOWNORMAL, ewNoWait, Code);
  if not Result then
  begin
    RcStampWindowLog('uninstaller could not start the window: ' + SysErrorMessage(Code));
    DelTree(Dest, True, True, True);
  end;
end;

function InitializeUninstall(): Boolean;
var
  Response: Integer;
  Msg: String;
begin
#if RollcallTestArgs == "1"
  Log('[Setup] test arguments compiled in');
#endif
  ShouldPurgeUserData := False;
  RcSweepOldAdminFolders;
  RcProgressFile := '';
  if not IsAdmin then
  begin
    RcRequestFile := RcParam('RCPROGRESS');
    RcProgressFile := RcRequestFile;
  end
  else if UninstallSilent and RcFlag('RCRUN') then
  begin
    // No caller-supplied path is ever opened. Like a legacy silent
    // uninstall, a run with no private progress file can still uninstall.
    RcProgressFile := RcAdminRunFile;
    if RcProgressFile = '' then
      Log('[RollCall] could not make a private uninstall folder: no progress lines');
  end;
  Log('[RollCall] uninstaller {#MyAppVersion} build {#MyBuildNumber} flavor={#MyAppFlavor}' +
    ' silent=' + RcBool(UninstallSilent) + ' window-run=' + RcBool(RcProgressFile <> ''));
  // /SILENT and /VERYSILENT suppress MsgBox (it returns 0, which falls
  // through to the else branch and aborts uninstall). In silent mode just
  // proceed without prompting; the user-data purge stays off (the user
  // didn't ask for it). When its box is ticked the uninstall window has it
  // removed at the player's level; an elevated window never deletes it
  // itself (its folder is named by the player's environment).
  if UninstallSilent then
  begin
    if RcProgressFile <> '' then
      RcLine('hello ' + IntToStr(RcGetCurrentProcessId) + ' {#MyAppVersion} {#MyBuildNumber} uninstall');
    Result := True;
    Exit;
  end;
  if (not RcFlag('RCWIZARD')) and RcHandOverUninstall then
  begin
    Result := False;
    Exit;
  end;
  if IsAdmin then
  begin
    // As administrator the settings stay: the folder belongs to the player
    // (over the shoulder, the current profile is the administrator's own).
    Msg :=
      '{#MyAppName} will be removed from your computer.' + #13#10 + #13#10 +
      'Your accounts and settings will not be removed. They are in ' +
      '%USERPROFILE%\.config\{#ConfigDirName}; you can delete that folder yourself.';
    Result := MsgBox(Msg, mbConfirmation, MB_OKCANCEL) = IDOK;
    Exit;
  end;
  Msg :=
    '{#MyAppName} will be removed from your computer.' + #13#10 + #13#10 +
    'Do you also want to remove your saved settings, accounts, and profiles?' + #13#10 + #13#10 +
    '  Yes   — Remove the app AND wipe settings/accounts/profiles.' + #13#10 +
    '  No    — Remove the app, keep settings for a future reinstall (recommended).' + #13#10 +
    '  Cancel — Don''t uninstall anything.' + #13#10 + #13#10 +
    'Note: saved passwords are stored in Windows Credential Locker and are not ' +
    'removed by either option. To remove saved passwords, clear them from inside ' +
    'the app before uninstalling, or use Windows Credential Manager.';
  Response := MsgBox(Msg, mbConfirmation, MB_YESNOCANCEL);
  case Response of
    IDYES:    begin ShouldPurgeUserData := True;  Result := True;  end;
    IDNO:     begin ShouldPurgeUserData := False; Result := True;  end;
    IDCANCEL: Result := False;
  else
    Result := False;
  end;
end;

// The stock wizard runs this only as the player. Require a drive-absolute
// profile below the root. Reject empty components and dot/space aliases
// instead of letting Windows resolve them to a different folder.
function RcValidStockProfile(const Profile: String): Boolean;
var
  I: Integer;
  Path: String;
begin
  Result := False;
  if Length(Profile) <= 3 then Exit;
  if Pos(Profile[1], 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz') = 0 then Exit;
  if Copy(Profile, 2, 2) <> ':\' then Exit;
  Path := Profile + '\';
  for I := 4 to Length(Path) do
  begin
    if (Path[I] < #32) or (Pos(Path[I], '/:*?"<>|') <> 0) then Exit;
    if (Path[I] = '\') and (Pos(Path[I - 1], '\. ') <> 0) then Exit;
  end;
  Result := True;
end;

procedure RcRemoveStockSettings(Profile: String);
var
  ConfigDir: String;
begin
  Profile := RemoveBackslashUnlessRoot(Profile);
  if not RcValidStockProfile(Profile) then
  begin
    Log('[RollCall] invalid player profile, settings left in place');
    if not UninstallSilent then
      MsgBox('Your settings, accounts, and profiles were not removed.' + #13#10 +
        'The uninstaller could not verify your Windows profile folder.' + #13#10 +
        'The usual location is %USERPROFILE%\.config\{#ConfigDirName}.',
        mbError, MB_OK);
    Exit;
  end;
  ConfigDir := Profile + '\.config\{#ConfigDirName}';
  if DirExists(ConfigDir) then
    DelTree(ConfigDir, True, True, True);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RcLine('removing')
  else if CurUninstallStep = usPostUninstall then
  begin
    RcLine('removed');
    if ShouldPurgeUserData and (not IsAdmin) then
      RcRemoveStockSettings(GetEnv('USERPROFILE'));
  end;
end;

procedure DeinitializeUninstall();
begin
  RcLine('end');
end;
