"""The stock uninstaller's explicit per-user settings removal."""
from pathlib import Path

ISS = (Path(__file__).resolve().parents[1] / "packaging/windows/installer.iss").read_text(encoding="utf-8")


def test_stock_yes_reads_the_profile_only_for_a_non_admin():
    body = ISS.split("procedure CurUninstallStepChanged", 1)[1].split("procedure DeinitializeUninstall", 1)[0]
    assert "ExpandConstant('{userprofile}" not in body
    assert "if ShouldPurgeUserData and (not IsAdmin) then\n      RcRemoveStockSettings(GetEnv('USERPROFILE'));" in body
    assert ISS.count("RcRemoveStockSettings(") == 2  # declaration and guarded call


def test_stock_removal_rejects_bad_profiles_before_appending_the_fixed_subfolder():
    body = ISS.split("procedure RcRemoveStockSettings", 1)[1].split("procedure CurUninstallStepChanged", 1)[0]
    assert "if not RcValidStockProfile(Profile) then" in body
    assert body.count("Log(") == 1
    assert body.index("Exit;") < body.index(r"ConfigDir := Profile + '\.config\{#ConfigDirName}'")
    assert "DelTree(ConfigDir, True, True, True)" in body
