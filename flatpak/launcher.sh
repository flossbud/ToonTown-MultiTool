#!/bin/bash
python3 /app/lib/toontown-multitool/utils/linux_cpu.py || exit $?
exec python3 /app/lib/toontown-multitool/main.py "$@"
