"""Check Darwin spawn and descriptor handling with harmless system commands."""
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.macos_spawn import DarwinSpawn, METHOD, UNAVAILABLE


def check(api, argv, directory, expected):
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        pid = api.spawn(argv, directory, {"TTMT_SLICE": "spawn-ok"}, out.fileno(), err.fileno())
        _, status = os.waitpid(pid, 0)
        code = os.waitstatus_to_exitcode(status)
        out.seek(0)
        err.seek(0)
        streams = out.read().decode(), err.read().decode()
        print(f"pid={pid} status={code} stdout={streams[0]!r} stderr={streams[1]!r}")
        if code or streams != expected:
            raise RuntimeError("Unexpected exit status or captured output")


def main():
    try:
        api = DarwinSpawn()
    except (AttributeError, OSError):
        print(UNAVAILABLE)
        return 1
    print(METHOD, flush=True)
    try:
        import fcntl
        with tempfile.TemporaryDirectory() as temp, open(os.devnull) as extra:
            directory = os.path.realpath(temp)
            fd = fcntl.fcntl(extra.fileno(), fcntl.F_DUPFD, 90)
            try:
                os.set_inheritable(fd, True)
                check(api, ["/usr/bin/true"], directory, ("", ""))
                command = (f'test ! -e /dev/fd/{fd} || exit 23\n'
                           'printf "%s\\n" "$TTMT_SLICE"\npwd -P\nprintf "stderr-ok\\n" >&2')
                check(api, ["/bin/sh", "-c", command], directory,
                      (f"spawn-ok\n{directory}\n", "stderr-ok\n"))
            finally:
                os.close(fd)
    except Exception as exc:
        print(f"Separate start check failed ({type(exc).__name__}, errno={getattr(exc, 'errno', None)})")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
