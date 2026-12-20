# build_env.sh - pinned macOS build outputs, validated during the Task 3 bring-up.
# Sourced by build-macos.yml / test-macos.yml and exported into the PyInstaller
# spec env (TTMT_LSMINVER).
#
# GitHub no longer reliably serves Intel (macos-13) runners, so the universal2
# .app is built on ONE Apple-Silicon runner: the x86_64 slice under Rosetta 2,
# the arm64 slice natively, then lipo-merged. Both slices use the SAME
# python-build-standalone (PBS) interpreter so the two trees are structurally
# identical before lipo. Validated locally on Apple Silicon: both slices build,
# merge to a fully-fat bundle, sign under the hardened runtime, and --self-check
# clean (arm64 native AND x86_64 under Rosetta).
export PBS_RELEASE="20260610"      # python-build-standalone release tag
export PBS_PYTHON="3.12.13"        # cpython version (identical on both arches)
# SHA-256 of the apple-darwin install_only archives for the release above.
export PBS_SHA256_X86="ba02164e4db381af8c288c0bc1657584a835e9121a0fa2836b0f2e712ff8cdf5"
export PBS_SHA256_ARM="e18ddd4c1e8f4a1d6c4590b37f423d76aec734447edc20ed08e93983d95f2132"
export TTMT_LSMINVER="12.0"        # max minOS across bundled Mach-O (Qt 6.8 floor)
# Informational: PySide6 both arches resolve from requirements.txt (the lock).
export PYSIDE_RESOLVED="6.8.3"
