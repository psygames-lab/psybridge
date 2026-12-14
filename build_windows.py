"""Build a standalone Windows PsyBridge for desktop games."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def build(destination):
    root = Path(__file__).resolve().parent
    with TemporaryDirectory() as temp:
        entry = Path(temp) / "bridge_main.py"
        entry.write_text("from psybridge.__main__ import main\nmain()\n", encoding="utf-8")
        subprocess.run([
            sys.executable, "-I", "-m", "PyInstaller", "--onedir", "--name", "PsyBridge", "--log-level", "WARN",
            "--paths", str(root), "--collect-all", "pylsl", "--distpath", str(destination),
            "--specpath", temp, "--workpath", temp, str(entry),
        ], cwd=root, check=True)


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parent / "dist")
