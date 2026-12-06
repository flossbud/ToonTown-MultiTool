"""Monitor names on Windows, from the display configuration: the name a
monitor reports itself ("DELL U2720Q"), keyed by the GDI device name
("\\\\.\\DISPLAY1") that EnumDisplayMonitors gives. Only the Settings
picker shows these; the arranging uses the device names.

QueryDisplayConfig + DisplayConfigGetDeviceInfo (Windows 7 and later).
"""
from __future__ import annotations

QDC_ONLY_ACTIVE_PATHS = 0x2
GET_SOURCE_NAME = 1
GET_TARGET_NAME = 2
ERROR_INSUFFICIENT_BUFFER = 122
# DISPLAYCONFIG_VIDEO_OUTPUT_TECHNOLOGY of a laptop's own panel.
BUILT_IN = (0x80000000, 11, 13)       # INTERNAL, DISPLAYPORT_EMBEDDED, UDI_EMBEDDED


def friendly_names(ctypes, wt) -> list:
    """[(device, friendly name, built in)] per active display path; the
    first path of a source wins (cloned displays)."""
    S = ctypes.Structure
    u32 = ctypes.c_uint32

    class LUID(S):
        _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]

    class SOURCE(S):
        _fields_ = [("adapterId", LUID), ("id", u32), ("modeInfoIdx", u32),
                    ("statusFlags", u32)]

    class RATIONAL(S):
        _fields_ = [("Numerator", u32), ("Denominator", u32)]

    class TARGET(S):
        _fields_ = [("adapterId", LUID), ("id", u32), ("modeInfoIdx", u32),
                    ("outputTechnology", u32), ("rotation", u32), ("scaling", u32),
                    ("refreshRate", RATIONAL), ("scanLineOrdering", u32),
                    ("targetAvailable", wt.BOOL), ("statusFlags", u32)]

    class PATH(S):
        _fields_ = [("sourceInfo", SOURCE), ("targetInfo", TARGET), ("flags", u32)]

    class MODE(S):
        _fields_ = [("infoType", u32), ("id", u32), ("adapterId", LUID),
                    ("data", ctypes.c_ubyte * 48)]

    class HEADER(S):
        _fields_ = [("type", u32), ("size", u32), ("adapterId", LUID), ("id", u32)]

    class SOURCE_NAME(S):
        _fields_ = [("header", HEADER), ("viewGdiDeviceName", wt.WCHAR * 32)]

    class TARGET_NAME(S):
        _fields_ = [("header", HEADER), ("flags", u32), ("outputTechnology", u32),
                    ("edidManufactureId", ctypes.c_uint16),
                    ("edidProductCodeId", ctypes.c_uint16),
                    ("connectorInstance", u32),
                    ("monitorFriendlyDeviceName", wt.WCHAR * 64),
                    ("monitorDevicePath", wt.WCHAR * 128)]

    u = ctypes.WinDLL("user32")
    u.GetDisplayConfigBufferSizes.argtypes = [u32, ctypes.POINTER(u32), ctypes.POINTER(u32)]
    u.GetDisplayConfigBufferSizes.restype = ctypes.c_long
    u.QueryDisplayConfig.argtypes = [u32, ctypes.POINTER(u32), ctypes.POINTER(PATH),
                                     ctypes.POINTER(u32), ctypes.POINTER(MODE), ctypes.c_void_p]
    u.QueryDisplayConfig.restype = ctypes.c_long
    u.DisplayConfigGetDeviceInfo.argtypes = [ctypes.c_void_p]
    u.DisplayConfigGetDeviceInfo.restype = ctypes.c_long

    for _attempt in range(3):
        n_paths, n_modes = u32(0), u32(0)
        if u.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(n_paths),
                                         ctypes.byref(n_modes)):
            return []
        paths = (PATH * max(1, n_paths.value))()
        modes = (MODE * max(1, n_modes.value))()
        rc = u.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(n_paths), paths,
                                  ctypes.byref(n_modes), modes, None)
        if rc == 0:
            break
        if rc != ERROR_INSUFFICIENT_BUFFER:
            return []
    else:
        return []

    out, seen = [], set()
    for i in range(n_paths.value):
        p = paths[i]
        src = SOURCE_NAME()
        src.header.type, src.header.size = GET_SOURCE_NAME, ctypes.sizeof(SOURCE_NAME)
        src.header.adapterId, src.header.id = p.sourceInfo.adapterId, p.sourceInfo.id
        if u.DisplayConfigGetDeviceInfo(ctypes.byref(src)):
            continue
        device = src.viewGdiDeviceName
        if device in seen:
            continue
        tgt = TARGET_NAME()
        tgt.header.type, tgt.header.size = GET_TARGET_NAME, ctypes.sizeof(TARGET_NAME)
        tgt.header.adapterId, tgt.header.id = p.targetInfo.adapterId, p.targetInfo.id
        friendly, tech = "", p.targetInfo.outputTechnology
        if not u.DisplayConfigGetDeviceInfo(ctypes.byref(tgt)):
            friendly, tech = tgt.monitorFriendlyDeviceName, tgt.outputTechnology
        seen.add(device)
        out.append((device, friendly, tech in BUILT_IN))
    return out
