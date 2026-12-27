"""Select the Mac engine before any application or PySide import."""
import sys

from utils import engine_payload

engine_payload.activate(sys.argv[1:], sys._MEIPASS)
