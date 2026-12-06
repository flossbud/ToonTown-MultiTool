"""Web panels: ToonHQ and TTR Tracker, opened from an emblem on every strip.

sites.py   the two sites
state.py   per-site state, the button state rule, what is saved
panels.py  the controller the strips and Settings talk to (no engine yet;
           a fake one behind TTMT_WEB_PANELS_FAKE)
local_access.py  lets TTR Tracker's page reach the game on this computer

No web engine is imported here.
"""
