"""Build a standalone Windows PsyBridge for desktop games."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def build(destination, desktop=False):
    root = Path(__file__).resolve().parent
    with TemporaryDirectory() as temp:
        entry = Path(temp) / "bridge_main.py"
        if desktop:
            entry.write_text("from psybridge.desktop import launch\nfrom psybridge.__main__ import parse_args\n"
                             "launch(parse_args(['--desktop']))\n", encoding="utf-8")
            options = ["--name", "PsyBridge Desktop", "--windowed", "--hidden-import", "pystray._win32",
                       "--collect-data", "customtkinter", "--icon", str(root / "psybridge/assets/psybridge.png"),
                       "--add-data", f"{root / 'psybridge/assets'}:psybridge/assets"]
        else:
            entry.write_text("from psybridge.__main__ import main\nmain()\n", encoding="utf-8")
            options = ["--name", "PsyBridge", "--exclude-module", "psybridge.desktop"]
        subprocess.run([
            sys.executable, "-I", "-m", "PyInstaller", "--onedir", *options, "--log-level", "WARN",
            "--paths", str(root), "--collect-all", "pylsl", "--distpath", str(destination),
            "--specpath", temp, "--workpath", temp, str(entry),
        ], cwd=root, check=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path, nargs="?", default=Path(__file__).resolve().parent / "dist")
    parser.add_argument("--desktop", action="store_true")
    args = parser.parse_args()
    build(args.destination.resolve(), args.desktop)
