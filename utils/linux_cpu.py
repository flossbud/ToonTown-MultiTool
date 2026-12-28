"""Check before the first Qt import. QtCore itself aborts on older CPUs."""

import os
import sys

CPU_MESSAGE = "MultiTool can't start on this computer. Its processor lacks features this version needs (x86-64-v2, such as SSE4.2 and POPCNT)."
LIBC_MESSAGE = "MultiTool can't start on this computer. This version needs glibc 2.34 or later (Ubuntu 22.04, Debian 12, Mint 21 or newer)."
_REQUIRED = {"cx16", "lahf_lm", "popcnt", "ssse3", "sse4_1", "sse4_2"}


def _cpuinfo():
    with open("/proc/cpuinfo", encoding="ascii", errors="replace") as info:
        return info.read()


def _flags(info):
    for line in info.splitlines():
        key, _, value = line.partition(":")
        if key.strip() == "flags" and value.strip():
            yield set(value.split())


def supports_v2(info):
    # The bootloader / Flatpak runtime has already established x86-64.
    # Linux normally calls SSE3 "pni". Check each visible logical CPU.
    cpus = list(_flags(info))
    return bool(cpus) and all(_REQUIRED <= flags and flags & {"pni", "sse3"}
                              for flags in cpus)


def _notice(message):
    """Use the app's X11 opener before any Qt libraries can load."""
    from textwrap import wrap
    from Xlib import X, XK
    if __package__:
        from utils.x11_display import open_display
    else:  # Flatpak runs this file directly, with utils/ on sys.path.
        from x11_display import open_display

    connection = open_display()
    try:
        screen = connection.screen()
        lines = wrap(message, 68)
        width, height = 460, 90 + 18 * len(lines)
        window = screen.root.create_window(
            max(0, (screen.width_in_pixels - width) // 2),
            max(0, (screen.height_in_pixels - height) // 2),
            width, height, 1, X.CopyFromParent, background_pixel=screen.white_pixel,
            event_mask=X.ExposureMask | X.ButtonPressMask | X.KeyPressMask)
        window.set_wm_name("ToonTown MultiTool")
        window.set_wm_protocols([connection.intern_atom("WM_DELETE_WINDOW")])
        gc = window.create_gc(foreground=screen.black_pixel, font=connection.open_font("fixed"))
        window.map()
        while True:
            event = connection.next_event()
            if event.type == X.Expose:
                for i, line in enumerate(lines):
                    window.draw_text(gc, 22, 30 + i * 18, line)
                window.rectangle(gc, width // 2 - 36, height - 47, 72, 28)
                window.draw_text(gc, width // 2 - 6, height - 29, "OK")
                connection.flush()
            elif event.type in (X.ClientMessage, X.ButtonPress):
                break
            elif event.type == X.KeyPress and connection.keycode_to_keysym(event.detail, 0) in (
                    XK.XK_Escape, XK.XK_Return, XK.XK_space):
                break
    finally:
        connection.close()


def require_v2():
    try:
        info = _cpuinfo()
    except OSError:
        info = ""
    if supports_v2(info):
        return
    if not any(_flags(info)):
        # A sandbox may hide procfs. Leave detection to Qt in that case.
        print("[CPU] No flags available from /proc/cpuinfo, continuing.", file=sys.stderr, flush=True)
        return
    _stop(CPU_MESSAGE)


def _libc():
    return tuple(map(int, os.confstr("CS_GNU_LIBC_VERSION").split()[1].split(".")[:2]))


def require_libc():
    """The AppImage and the .deb use the system's glibc. The bootloader and
    Python start on much older ones, so the first Qt import would fail with a
    traceback that only a terminal shows."""
    try:
        old = _libc() < (2, 34)
    except (AttributeError, IndexError, OSError, ValueError):
        return
    if old:
        _stop(LIBC_MESSAGE)


def _stop(message):
    print(message, file=sys.stderr, flush=True)
    if sys.argv[1:2] in (["--self-check"], ["--self-check-web"]):
        raise SystemExit(1)  # nobody is there to press OK
    try:
        _notice(message)
    except Exception:
        # A headless or unreachable X server still gets stderr and a failed exit.
        pass
    raise SystemExit(1)


if __name__ == "__main__":
    require_v2()
