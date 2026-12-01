"""Build committed sources, then exercise the installed distribution outside the checkout."""

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def check_wheel():
    repo = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        checkout = work / "source"
        archive = work / "source.zip"
        subprocess.run(
            ["git", "archive", "--format=zip", "-o", archive, "HEAD"], cwd=repo, check=True
        )
        with zipfile.ZipFile(archive) as source:
            source.extractall(checkout)
        env = os.environ.copy()
        env.pop("PYTHONPATH", None)
        env.pop("VIRTUAL_ENV", None)
        env["BBSYNC_HOME"] = str(work / "profile")
        env["PYTHONUTF8"] = "1"

        def run(*args, cwd=work):
            subprocess.run(args, cwd=cwd, env=env, check=True)

        run("uv", "build", "--wheel", "--out-dir", work / "dist", cwd=checkout)
        run("uv", "venv", "--python", sys.executable, work / "env")
        windows = os.name == "nt"
        bin_dir = work / "env" / ("Scripts" if windows else "bin")
        python = bin_dir / ("python.exe" if windows else "python")
        requirements = work / "requirements.txt"
        run(
            "uv",
            "export",
            "--locked",
            "--extra",
            "dev",
            "--no-emit-project",
            "--quiet",
            "-o",
            requirements,
            cwd=checkout,
        )
        run("uv", "pip", "install", "--python", python, "-r", requirements)
        (wheel,) = (work / "dist").glob("*.whl")
        run("uv", "pip", "install", "--python", python, "--no-deps", wheel)
        run(bin_dir / ("bbsync.exe" if windows else "bbsync"), "tasks")
        run(python, "-m", "bbsync.cli", "tasks")
        for name in ("test_profile_workflow.py", "test_dashboard.py"):
            shutil.copy(checkout / "tests" / name, work / name)
        run(python, "-m", "pytest", "-q", "test_profile_workflow.py", "test_dashboard.py")


if __name__ == "__main__":
    check_wheel()
