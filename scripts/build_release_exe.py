r"""One-Click Windows Customer Release Packager (Single-File `CoDive.exe` + GitHub Release Assets).

Usage:
    # Build customer single-file standalone `CoDive.exe` + GitHub Release assets (`dist/release/`):
    .\.venv\Scripts\python.exe scripts/build_release_exe.py --release --install-pyinstaller

    # Build fast-startup folder distribution + zip only:
    .\.venv\Scripts\python.exe scripts/build_release_exe.py --install-pyinstaller
"""

from __future__ import annotations

import argparse
import hashlib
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
RELEASE_DIR = DIST_DIR / "release"
BUILD_DIR = ROOT / "build"

USER_GUIDE_TXT = """======================================================
  ✦ CoDive 智能电脑助手（零门槛极简版）使用说明
======================================================

【只需 3 步，30 秒开始使用】

1. 直接双击打开 `CoDive.exe`（无需安装 Python，无需解压配置）。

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


def write_windows_version_file(version_str: str) -> Path:
    parts = [int(x) if x.isdigit() else 0 for x in (version_str.split(".") + ["0", "0", "0"])[:4]]
    vtup = tuple(parts)
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    vfile = BUILD_DIR / "file_version_info.txt"
    content = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={vtup},
    prodvers={vtup},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040904B0',
          [
            StringStruct('CompanyName', 'HKUST(GZ) DIAL Lab'),
            StringStruct('FileDescription', 'CoDive — 零门槛全双工智能电脑助手'),
            StringStruct('FileVersion', '{version_str}.0'),
            StringStruct('InternalName', 'CoDive'),
            StringStruct('LegalCopyright', 'MIT License (c) 2026 HKUST(GZ) DIAL Lab'),
            StringStruct('OriginalFilename', 'CoDive.exe'),
            StringStruct('ProductName', 'CoDive 智能电脑助手'),
            StringStruct('ProductVersion', '{version_str}.0')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    vfile.write_text(content, encoding="utf-8")
    return vfile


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


def build_pyinstaller_args(
    onefile: bool = False,
    name: str = "CoDive",
    version_file: Path | None = None,
) -> list[str]:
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
        sep = ";" if os.name == "nt" else ":"
        cmd.extend(["--icon", str(icon_candidate)])
        cmd.extend(["--add-data", f"{icon_candidate}{sep}assets"])

    if version_file is not None and version_file.is_file() and os.name == "nt":
        cmd.extend(["--version-file", str(version_file)])

    cmd.append(str(ENTRY))
    return cmd


def package_consumer_zip(onefile: bool, app_name: str = "CoDive") -> Path:
    from nano_skydive import __version__

    zip_path = DIST_DIR / f"CoDive-v{__version__}-Windows-Portable.zip"
    if zip_path.exists():
        zip_path.unlink()

    staging = DIST_DIR / f"CoDive-v{__version__}-Portable"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)

    (staging / "使用说明（30秒上手）.txt").write_text(USER_GUIDE_TXT, encoding="utf-8")

    if onefile:
        exe_src = DIST_DIR / f"{app_name}.exe"
        shutil.copy2(exe_src, staging / "CoDive.exe")
    else:
        folder_src = DIST_DIR / app_name
        shutil.copytree(folder_src, staging / "app")
        (staging / "双击启动 CoDive.bat").write_bytes(QUICK_LAUNCH_BAT.encode("gbk", errors="replace"))

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_p in sorted(staging.rglob("*")):
            if file_p.is_file():
                arcname = Path(f"CoDive-v{__version__}") / file_p.relative_to(staging)
                zf.write(file_p, arcname=str(arcname))

    return zip_path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build standalone CoDive Windows customer release (.exe + GitHub Release assets).")
    ap.add_argument("--onefile", action="store_true", help="Pack into a single standalone CoDive.exe.")
    ap.add_argument("--release", action="store_true", help="Build full GitHub Release asset suite (single-file CoDive.exe + Portable.zip + SHA256SUMS.txt).")
    ap.add_argument("--install-pyinstaller", action="store_true", help="Auto-install PyInstaller if missing.")
    ap.add_argument("--dry-run-cmd", action="store_true", help="Print the PyInstaller command without executing.")
    args = ap.parse_args(argv)

    if args.dry_run_cmd:
        cmd = build_pyinstaller_args(onefile=args.onefile or args.release)
        print(" ".join(cmd))
        return 0

    sys.path.insert(0, str(ROOT))
    from nano_skydive import __version__

    icon_p = ROOT / "assets" / "codive.ico"
    if not icon_p.is_file():
        from scripts.gen_app_icon import generate_codive_ico

        generate_codive_ico(icon_p)

    vfile = write_windows_version_file(__version__)
    ensure_pyinstaller(auto_install=args.install_pyinstaller)
    os.chdir(ROOT)

    if args.release:
        if RELEASE_DIR.exists():
            shutil.rmtree(RELEASE_DIR)
        RELEASE_DIR.mkdir(parents=True, exist_ok=True)

        # 1) Build Portable Fast-Launch Folder ZIP first (`CoDive-vX.Y.Z-Windows-Portable.zip`)
        print("\n[Release 1/2] Building Fast-Startup Portable Folder Package...")
        subprocess.check_call(build_pyinstaller_args(onefile=False, name="CoDive", version_file=vfile))
        portable_zip = package_consumer_zip(onefile=False, app_name="CoDive")
        rel_zip = RELEASE_DIR / portable_zip.name
        shutil.copy2(portable_zip, rel_zip)

        # 2) Build Customer-Facing Single-File Standalone `CoDive.exe`!
        print("\n[Release 2/2] Building Single-File Customer Executable `CoDive.exe`...")
        subprocess.check_call(build_pyinstaller_args(onefile=True, name="CoDive-Single", version_file=vfile))
        single_exe = DIST_DIR / "CoDive-Single.exe"
        rel_exe_plain = RELEASE_DIR / "CoDive.exe"
        shutil.copy2(single_exe, rel_exe_plain)

        # Write SHA256SUMS.txt
        sums_lines = [
            f"{sha256_file(rel_exe_plain)}  {rel_exe_plain.name}",
            f"{sha256_file(rel_zip)}  {rel_zip.name}",
        ]
        sums_file = RELEASE_DIR / "SHA256SUMS.txt"
        sums_file.write_text("\n".join(sums_lines) + "\n", encoding="utf-8")

        print("\n=== GitHub Release Assets Ready ===")
        for f in sorted(RELEASE_DIR.iterdir()):
            print(f"  - {f.name} ({f.stat().st_size / (1024 * 1024):.1f} MB)")
        return 0

    cmd = build_pyinstaller_args(onefile=args.onefile, version_file=vfile)
    print("[Build] Running PyInstaller:", " ".join(cmd))
    subprocess.check_call(cmd)
    zip_out = package_consumer_zip(onefile=args.onefile)
    print(f"\n[Build Complete] Package: {zip_out} ({zip_out.stat().st_size / (1024 * 1024):.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
