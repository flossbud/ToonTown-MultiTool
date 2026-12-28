#!/bin/bash
# Run only on the mounted, verified DMG, after both packaged self-checks.
set -eu
APP=$1
probe=$(mktemp -d "$RUNNER_TEMP/loader-check.XXXXXXXX")
trap 'rm -rf "$probe"' EXIT

csrutil status || echo "::warning::Could not read System Integrity Protection status"

# Collect all signatures even if one fails. A failed signature check always
# fails this step, including on a runner that loads the hardened control.
bad_signature=0
check_signature() {
    local binary=$1 arch=$2 expected=$3
    echo "--- signature: $binary ($arch)"
    if ! codesign -d --verbose=4 -a "$arch" "$binary" >"$probe/flags" 2>&1; then
        bad_signature=1
    fi
    cat "$probe/flags"
    if ! grep -Eq 'flags=0x[[:xdigit:]]+\(([^,)]*,)*runtime[,)]' "$probe/flags"; then
        echo "::error::Missing hardened runtime on $binary"
        bad_signature=1
    fi
    # Recent codesign defaults to a human-readable dictionary. Older tools
    # write the plist to stdout with the legacy colon form.
    if ! codesign -d --entitlements - --xml -a "$arch" "$binary" >"$probe/entitlements" &&
       ! codesign -d --entitlements :- -a "$arch" "$binary" >"$probe/entitlements"; then
        echo "::error::Cannot inspect entitlements on $binary"
        bad_signature=1
    elif [ -s "$probe/entitlements" ]; then
        cat "$probe/entitlements"
        if ! python - "$probe/entitlements" "$expected" <<'PY'
import plistlib
import sys

with open(sys.argv[1], "rb") as entitlements:
    values = plistlib.load(entitlements)
    if not isinstance(values, dict):
        sys.exit("Expected an entitlement dictionary")
    if "com.apple.security.cs.allow-dyld-environment-variables" in values:
        sys.exit("Unexpected loader environment entitlement")
expected = {}  # Hardened control with no entitlements.
if sys.argv[2]:
    with open(sys.argv[2], "rb") as policy:
        expected = plistlib.load(policy)
# Compare canonical plists so integer 1 cannot stand in for boolean true.
if plistlib.dumps(values) != plistlib.dumps(expected):
    sys.exit("Unexpected entitlements for this executable")
PY
        then
            echo "::error::Unsafe or unreadable entitlements on $binary"
            bad_signature=1
        fi
    elif [ "$binary" = "$probe/hardened" ]; then
        echo "(no entitlements)"
    else
        echo "::error::Missing entitlement data on $binary"
        bad_signature=1
    fi
}

echo "Main app and --ghost-renderer use the same executable"
script_dir=$(cd "$(dirname "$0")" && pwd)
main_seen=0
legacy_seen=0
current_seen=0
helper="PySide6/Qt/lib/QtWebEngineCore.framework/Versions/A/Helpers/QtWebEngineProcess.app/Contents/MacOS/QtWebEngineProcess"
# Scan by file type, including executables inside frameworks. A new
# executable needs an explicit entitlement policy before it can ship.
find "$APP" -type f -print0 >"$probe/files"
while IFS= read -r -d '' binary; do
    kind=$(LC_ALL=C file -b "$binary")
    case "$kind" in
        *Mach-O*executable*) ;;
        *Mach-O*)
            for cpu in arm64 x86_64; do
                if ! codesign -d --verbose=4 --entitlements - --xml -a "$cpu" "$binary" >"$probe/library" 2>"$probe/info"; then
                    echo "::error::Cannot read library signature on $binary"
                    bad_signature=1
                elif [ -s "$probe/library" ]; then
                    echo "::error::Library carries entitlements on $binary"
                    bad_signature=1
                elif ! grep -Eq 'flags=0x[[:xdigit:]]+\(([^,)]*,)*runtime[,)]' "$probe/info"; then
                    # The wheels sign only their arm64 half, without this flag.
                    echo "::error::Library was not signed by sign.sh: $binary"
                    bad_signature=1
                fi
            done
            continue ;;
        *) continue ;;
    esac
    case "$binary" in
        "$APP/Contents/MacOS/ToonTownMultiTool")
            main_seen=1
            policy="$script_dir/entitlements.plist" ;;
        "$APP/Contents/Frameworks/Engines/legacy/$helper")
            legacy_seen=1
            policy="$script_dir/webengine-entitlements.plist" ;;
        "$APP/Contents/Frameworks/Engines/current/$helper")
            current_seen=1
            policy="$script_dir/webengine-entitlements.plist" ;;
        *)
            echo "::error::No entitlement policy for $binary"
            bad_signature=1
            policy="" ;;
    esac
    # The build requires both slices. Also inspect any extra ones.
    arches=$(lipo "$binary" -archs)
    for required in x86_64 arm64; do
        case " $arches " in
            *" $required "*) ;;
            *) echo "::error::Missing $required on $binary"; bad_signature=1 ;;
        esac
    done
    for arch in $arches; do
        check_signature "$binary" "$arch" "$policy"
    done
done <"$probe/files"
if [ "$main_seen" != 1 ] || [ "$legacy_seen" != 1 ] || [ "$current_seen" != 1 ]; then
    echo "::error::Missing main executable or QtWebEngineProcess"
    bad_signature=1
fi

clang -dynamiclib -x c -o "$probe/check.dylib" -DMARKER="\"$probe/loaded\"" - <<'C'
#include <mach-o/dyld.h>
#include <stdio.h>
#include <unistd.h>
__attribute__((constructor)) static void mark(void) {
    char path[4096];
    uint32_t size = sizeof(path);
    const char *exe = _NSGetExecutablePath(path, &size) == 0 ? path : "(path too long)";
    FILE *file = fopen(MARKER, "a");
    if (file) {
        fprintf(file, "pid=%ld executable=%s\n", (long)getpid(), exe);
        fclose(file);
    }
}
C

echo 'int main(void) { return 0; }' | clang -x c -o "$probe/control" -
cp "$probe/control" "$probe/hardened"
codesign --force -s - --options runtime "$probe/hardened"
check_signature "$probe/hardened" "$(uname -m)" ""
echo "--- plain control"
DYLD_INSERT_LIBRARIES="$probe/check.dylib" "$probe/control"
test -s "$probe/loaded" || { echo "::error::Loader control failed"; exit 1; }
cat "$probe/loaded"
rm "$probe/loaded"

echo "--- hardened control"
control_loaded=0
DYLD_INSERT_LIBRARIES="$probe/check.dylib" "$probe/hardened"
if [ -e "$probe/loaded" ]; then
    cat "$probe/loaded"
    test -s "$probe/loaded" || { echo "::error::Empty control marker"; exit 1; }
    control_loaded=1
    echo "::warning::The hardened control also loaded the library. This runner cannot prove loader isolation. Signature checks remain mandatory."
    rm "$probe/loaded"
else
    echo "No marker"
fi

echo "--- signed app"
result=0
DYLD_INSERT_LIBRARIES="$probe/check.dylib" TTMT_NO_VENV_REEXEC=1 \
    "$APP/Contents/MacOS/ToonTownMultiTool" --self-check || result=$?
if [ -e "$probe/loaded" ]; then
    cat "$probe/loaded"
    if [ "$control_loaded" -eq 0 ]; then
        echo "::error::Signed app or a child loaded the environment-supplied library"
        exit 1
    fi
else
    echo "No marker"
fi
if [ "$bad_signature" -ne 0 ]; then exit 1; fi
exit "$result"
