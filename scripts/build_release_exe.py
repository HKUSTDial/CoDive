r"""One-Click Windows Consumer Release Packager (`CoDive.exe` + Ready-to-Share `.zip`).

Usage:
    # Build fast-startup folder distribution + zip (`dist/CoDive-Windows-傻瓜版.zip`, <0.6s launch):
    .\.venv\Scripts\python.exe scripts/build_release_exe.py --install-pyinstaller

    # Or build a single standalone executable (`dist/CoDive.exe`):
    .\.venv\Scripts\python.exe scripts/build_release_exe.py --onefile --install-pyinstaller
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENTRY = ROOT / "scripts" / "codive_desktop_entry.py"
DIST_DIR = ROOT / "dist"
BUILD_DIR = ROOT / "build"

USER_GUIDE_TXT = """======================================================
  ✦ CoDive 智能电脑助手（零门槛极简版）使用说明
======================================================

【只需 3 步，30 秒开始使用】

1. 双击打开文件夹里的 `CoDive.exe`（或根目录的 `双击启动 CoDive.bat`）。

2. 第一次打开时，屏幕中央会弹出欢迎卡片：
   - 粘贴您的 DeepSeek API 密钥（sk- 开头），点击【保存并开始使用】。
   - 密钥会自动安全保存在您自己电脑的个人目录中，以后打开无需再填！
   - （如果还没有密钥，直接点弹窗里的蓝色链接去 DeepSeek 官网即可获取）

3. 屏幕下方会出现一个简洁的半透明输入条：
   - 直接打字并点【发送】（或者点【语音】直接开口说话）：
     • “帮我上网查一下明天上海到北京的高铁”
     • “教我怎么在 Excel 里求和”（只画框指路，绝不抢您的鼠标）
     • “帮我写两页关于年度总结的幻灯片”
   - AI 操作过程中，您可以随时点击红色的【■ 停止】按钮一键停下，
     或者点右侧【⋯】查看后台画面、撤回上一步、更换密钥。
"""

QUICK_LAUNCH_BAT = '@echo off\r\ncd /d "%~dp0"\r\nstart "" "%~dp0app\\CoDive.exe"\r\n'


def ensure_pyinstaller(auto_install: bool) -> None:
    if importlib.util.find_spec("PyInstaller") is not None:
        return
    if not auto_install:
        raise RuntimeError(
            "PyInstaller is not installed in the current environment. "
            "Re-run with `--install-pyinstaller` or run `pip install pyinstaller`."
        )
    print("[Build] Installing PyInstaller into active virtual environment...")
    subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller"])


def build_pyinstaller_args(onefile: bool = False, name: str = "CoDive") -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--noconsole",
        "--name",
        name,
        "--paths",
        str(ROOT),
    ]
    cmd.append("--onefile" if onefile else "--onedir")

    # Essential runtime hidden imports for PyQt6, audio, input hooks, and async networking
    hidden_imports = [
        "nano_skydive",
        "codive",
        "PyQt6.QtCore",
        "PyQt6.QtGui",
        "PyQt6.QtWidgets",
        "PyQt6.QtMultimedia",
        "pynput.keyboard._win32",
        "pynput.mouse._win32",
        "sounddevice",
        "_sounddevice_data",
        "mss",
        "PIL",
        "httpx",
        "websockets",
        "edge_tts",
        "speech_recognition",
        "dotenv",
    ]
    for mod in hidden_imports:
        cmd.extend(["--hidden-import", mod])

    # Exclude heavy dev/optional packages not required by the DeepSeek consumer edition
    excludes = [
        "pytest",
        "_pytest",
        "google.genai",
        "grpc",
        "matplotlib",
        "scipy",
        "pandas",
        "tkinter",
        "IPython",
    ]
    for ex in excludes:
        cmd.extend(["--exclude-module", ex])

    icon_candidate = ROOT / "assets" / "codive.ico"
    if icon_candidate.is_file():
        cmd.extend(["--icon", str(icon_candidate)])

    cmd.append(str(ENTRY))
    return cmd


def package_consumer_zip(onefile: bool, app_name: str = "CoDive") -> Path:
    from nano_skydive import __version__

    zip_path = DIST_DIR / f"CoDive-v{__version__}-Windows-傻瓜版.zip"
    if zip_path.exists():
        zip_path.unlink()

    staging = DIST_DIR / f"CoDive-v{__version__}-傻瓜版"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)

    (staging / "使用说明（30秒上手）.txt").write_text(USER_GUIDE_TXT, encoding="utf-8")

    if onefile:
        exe_src = DIST_DIR / f"{app_name}.exe"
        shutil.copy2(exe_src, staging / f"{app_name}.exe")
    else:
        folder_src = DIST_DIR / app_name
        # Keep DLLs/_internal neatly inside `app/` while placing a 1-click launcher right at the root!
        shutil.copytree(folder_src, staging / "app")
        (staging / "双击启动 CoDive.bat").write_bytes(QUICK_LAUNCH_BAT.encode("gbk", errors="replace"))

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_p in sorted(staging.rglob("*")):
            if file_p.is_file():
                arcname = Path(f"CoDive-v{__version__}") / file_p.relative_to(staging)
                zf.write(file_p, arcname=str(arcname))

    return zip_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build standalone CoDive Windows consumer release (.exe + .zip).")
    ap.add_argument("--onefile", action="store_true", help="Pack into a single standalone CoDive.exe (slower cold start).")
    ap.add_argument("--install-pyinstaller", action="store_true", help="Auto-install PyInstaller if missing.")
    ap.add_argument("--dry-run-cmd", action="store_true", help="Print the PyInstaller command without executing.")
    args = ap.parse_args(argv)

    cmd = build_pyinstaller_args(onefile=args.onefile)
    if args.dry_run_cmd:
        print(" ".join(cmd))
        return 0

    ensure_pyinstaller(auto_install=args.install_pyinstaller)
    os.chdir(ROOT)
    print("[Build] Running PyInstaller:", " ".join(cmd))
    subprocess.check_call(cmd)
    zip_out = package_consumer_zip(onefile=args.onefile)
    size_mb = zip_out.stat().st_size / (1024 * 1024)
    print(f"\n[Build Complete] Ready-to-release consumer package: {zip_out} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
