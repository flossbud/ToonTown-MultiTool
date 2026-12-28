"""First custom runtime hook in both frozen executables."""
from utils.startup_environment import scrub_startup_environment

scrub_startup_environment()

# Earlier than PyInstaller's own Qt hook. Normal source runs can use older Qt.
import sys
if sys.platform == "linux" and getattr(sys, "frozen", False):
    from utils.linux_cpu import require_libc, require_v2
    require_libc()
    require_v2()
