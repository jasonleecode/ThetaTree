"""Launch the desktop app or test Tiger connectivity without a GUI."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys


def prepare_linux(check_only):
    """Use the local environment and avoid mixing different versions of Qt."""
    if sys.platform != "linux":
        return
    script = Path(__file__).resolve()
    venv = script.parent / ".venv"
    if (venv / "bin/python").is_file() and Path(sys.prefix).resolve() != venv.resolve():
        os.execv(venv / "bin/python", [str(venv / "bin/python"), str(script), *sys.argv[1:]])
    if check_only:
        return
    import PyQt6
    qt = Path(PyQt6.__file__).parent / "Qt6"
    libs = os.environ.get("LD_LIBRARY_PATH", "")
    os.environ["QT_PLUGIN_PATH"] = str(qt / "plugins")
    os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
    # Linux's loader reads LD_LIBRARY_PATH at process startup.
    if libs and libs.split(":")[0] != str(qt / "lib"):
        os.environ["LD_LIBRARY_PATH"] = f"{qt / 'lib'}:{libs}"
        os.execv(sys.executable, [sys.executable, str(script), *sys.argv[1:]])
    # Qt aborts the process if X11 rejects the connection. Give a useful
    # message first on headless hosts, without affecting Wayland or offscreen.
    if not os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
        tool = shutil.which("xdpyinfo")
        if not os.environ.get("DISPLAY") or (tool and subprocess.run(
            [tool], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ).returncode):
            raise SystemExit("无法连接桌面。请在图形桌面的终端启动，或用 ./run.sh --check 自检行情。")


def main():
    parser = argparse.ArgumentParser(description="自选行情 · 美股、港股和 A 股")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="预览模拟行情，不读取老虎配置")
    mode.add_argument("--check", action="store_true", help="自检各市场快照和历史数据")
    mode.add_argument("--claim", action="store_true", help="启动并将本机设为老虎行情主设备")
    args = parser.parse_args()
    prepare_linux(args.check)
    if args.check:
        from PyQt6.QtCore import QSettings
        from app_paths import AppPaths
        from feed import check
        return check(AppPaths.load(QSettings("TigerWatch", "Desktop")))
    from gui import run
    return run(args.demo, args.claim)


if __name__ == "__main__":
    raise SystemExit(main())
