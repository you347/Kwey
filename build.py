"""一键打包：onedir 产物 → 自检 → 便携 zip →（可选）Inno Setup 安装包。

用法：
    python build.py                 # 打包 + 自检 + 生成 release/Kwey-<ver>-win64.zip
    python build.py --console       # 带控制台的调试版
    python build.py --installer     # 额外编译安装包（需要 Inno Setup 6，找不到会给出安装指引）
    python build.py --skip-build    # 跳过 PyInstaller，只用现有 release/Kwey 重打 zip/安装包

产物（都在 release/）：
    Kwey/                              onedir 目录（分发需整目录）
    Kwey-<ver>-win64.zip               便携版
    Kwey-<ver>-win64-setup.exe         安装包（--installer）
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_DIST = "release"

ISCC_CANDIDATES = [
    r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    r"C:\Program Files\Inno Setup 6\ISCC.exe",
    r"C:\Program Files (x86)\Inno Setup 5\ISCC.exe",
]

# winget 默认按用户安装（%LOCALAPPDATA%\Programs\Inno Setup 6），不进 Program Files
ISCC_USER_CANDIDATES = [
    ("LOCALAPPDATA", "Programs", "Inno Setup 6", "ISCC.exe"),
    ("LOCALAPPDATA", "Programs", "Inno Setup 5", "ISCC.exe"),
]


def project_version() -> str:
    text = (ROOT / "app" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else "0.0.0"


def platform_tag(system: str | None = None, machine: str | None = None) -> str:
    """当前平台发布标签：win64 / linux-x64 / linux-arm64 / macos-arm64 ..."""
    system = system or sys.platform
    raw = (machine or platform.machine() or "").lower()
    if raw in ("amd64", "x86_64", "x64"):
        arch = "x64"
    elif raw in ("arm64", "aarch64"):
        arch = "arm64"
    else:
        arch = raw or "unknown"
    if system == "win32":
        return "win64" if arch == "x64" else f"win-{arch}"
    if system == "darwin":
        return f"macos-{arch}"
    return f"linux-{arch}"


def bundle_exe_name(system: str | None = None) -> str:
    return "Kwey.exe" if (system or sys.platform) == "win32" else "Kwey"


def release_archive_name(
    version: str, system: str | None = None, machine: str | None = None
) -> str:
    tag = platform_tag(system, machine)
    ext = "zip" if (system or sys.platform) == "win32" else "tar.gz"
    return f"Kwey-{version}-{tag}.{ext}"


def make_tar(folder: Path, target: Path) -> Path:
    """打便携 tar.gz（POSIX 保持顶层目录名与可执行位）。"""
    if target.exists():
        target.unlink()

    def _normalize(info: tarfile.TarInfo) -> tarfile.TarInfo:
        # Windows 文件系统不保存可执行位：主程序显式给 0755，保证 Linux/macOS 解压可运行
        if info.name == f"{folder.name}/Kwey":
            info.mode = 0o755
        return info

    with tarfile.open(target, "w:gz", compresslevel=9) as tf:
        tf.add(folder, arcname=folder.name, filter=_normalize)
    print(f"[build] tar.gz: {target} ({target.stat().st_size / 1024 / 1024:.1f} MB)")
    return target


def make_archive(folder: Path, target: Path) -> Path:
    if target.name.endswith(".zip"):
        return make_zip(folder, target)
    return make_tar(folder, target)


def make_zip(folder: Path, target: Path) -> Path:
    """打便携 zip（保持顶层目录名 Kwey/）。"""
    if target.exists():
        target.unlink()
    total = 0
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(folder.rglob("*")):
            if not path.is_file():
                continue
            zf.write(path, Path(folder.name) / path.relative_to(folder))
            total += path.stat().st_size
    print(f"[build] zip: {target} ({target.stat().st_size / 1024 / 1024:.1f} MB, 源 {total / 1024 / 1024:.1f} MB)")
    return target


# ---------------------------------------------------------------- 打包面收窄
# 发布包里不再带前端源码与开发演示页：js 用 esbuild --prod（minify + 代码分块、
# 无 source map）的产物替换；static 下的开发演示页剔除。失败时自动退回源码
# static（开发调试不受影响），只在日志里提示。
STATIC_PKG_EXCLUDES = shutil.ignore_patterns(
    "js",                # 用压缩 bundle 替换
    "leibox-preview.html",  # 组件演示页，运行时不需要
    ".dev", ".proto",
)


def build_frontend_prod() -> bool:
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        print("[build] 未找到 node，跳过前端压缩（发布包将携带 static/js 源码）")
        return False
    result = subprocess.run([node, "tools/frontend-build.mjs", "--prod"], cwd=ROOT)
    return result.returncode == 0


def prepare_static_pkg() -> Path | None:
    """生成发布用 static 副本（js=压缩 bundle，剔除演示页），失败返回 None 走源码。"""
    src = ROOT / "static"
    stage = ROOT / "build" / "static-pkg"
    js_stage = stage / "js"
    if js_stage.exists():
        # 上轮产物可能是全量源码/旧 chunk，整目录改名换新，避免残留明文 js
        trash = ROOT / "build" / f"static-pkg-js-old-{int(time.time())}"
        try:
            os.replace(js_stage, trash)
        except OSError as exc:
            print(f"[build] 无法重置前端打包目录，退回源码 static：{exc}")
            return None
    if not build_frontend_prod():
        return None
    bundled = ROOT / "build" / "frontend-prod"
    if not bundled.is_dir() or not (bundled / "app.js").is_file():
        print("[build] 前端压缩产物不完整，退回源码 static")
        return None
    shutil.copytree(src, stage, ignore=STATIC_PKG_EXCLUDES, dirs_exist_ok=True)
    shutil.copytree(bundled, js_stage)
    n = sum(1 for _ in js_stage.rglob("*") if _.is_file())
    print(f"[build] 发布面收窄：static/js 用压缩 bundle 替换（{n} 个文件），演示页已剔除")
    return stage


def run_native_build() -> bool:
    """关键 Python 模块编译为原生扩展（Nuitka/Cython，见 tools/build_native.py）。

    可选步骤：工具链缺失时仅提示，不阻断打包（对应模块仍以字节码随包）。
    """
    script = ROOT / "tools" / "build_native.py"
    if not script.is_file():
        return False
    result = subprocess.run([sys.executable, str(script)], cwd=ROOT)
    return result.returncode == 0



def resolve_sign_key(cli_key: str = "") -> Path | None:
    """找发布签名私钥：命令行 --sign-key > 环境 KWEY_SIGN_KEY > 仓库根 release-signing.key。"""
    if cli_key:
        path = Path(cli_key)
        return path if path.is_file() else None
    env = os.environ.get("KWEY_SIGN_KEY", "").strip()
    if env:
        path = Path(env)
        return path if path.is_file() else None
    default = ROOT / "release-signing.key"
    return default if default.is_file() else None


def sign_release(artifacts: list[Path], key_path: Path, out_dir: Path | None = None) -> int:
    """生成 SHA256SUMS 与 Ed25519 签名（SHA256SUMS.sig），供更新器离线验签。"""
    from app.update_sign import public_key_from_seed, seed_from_hex, sign as ed_sign

    artifacts = [Path(p) for p in artifacts if Path(p).is_file()]
    if not artifacts:
        print("[build] 没有可签名的发布产物")
        return 1
    out = Path(out_dir) if out_dir is not None else ROOT / "release"
    out.mkdir(parents=True, exist_ok=True)
    key_text = ""
    for line in key_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key_text = line
            break
    try:
        seed = seed_from_hex(key_text)
    except ValueError as exc:
        print(f"[build] 签名私钥格式错误: {exc}")
        return 1
    entries: dict[str, str] = {}
    import hashlib

    for path in artifacts:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        entries[path.name] = digest.hexdigest()
    manifest = "".join(f"{entries[name]}  {name}\n" for name in sorted(entries)).encode("utf-8")
    signature = ed_sign(manifest, seed)
    manifest_path = out / "SHA256SUMS"
    sig_path = out / "SHA256SUMS.sig"
    manifest_path.write_bytes(manifest)
    sig_path.write_text(base64.b64encode(signature).decode("ascii") + "\n", encoding="utf-8")
    print(f"[build] 已签名: {manifest_path} + {sig_path}（公钥 {public_key_from_seed(seed).hex()[:16]}…）")
    for line in manifest.decode("utf-8").splitlines():
        print("  " + line)
    return 0


def find_iscc() -> str | None:
    env = os.environ.get("ISCC_PATH")
    if env and Path(env).is_file():
        return env
    found = shutil.which("iscc") or shutil.which("ISCC")
    if found:
        return found
    for candidate in ISCC_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    for parts in ISCC_USER_CANDIDATES:
        base = os.environ.get(parts[0])
        if not base:
            continue
        path = Path(base).joinpath(*parts[1:])
        if path.is_file():
            return str(path)
    return None


def build_installer(version: str) -> int:
    if sys.platform != "win32":
        print("[build] 安装包仅支持 Windows（Inno Setup）；当前平台跳过")
        return 0
    iscc = find_iscc()
    if not iscc:
        print("[build] 未找到 Inno Setup（ISCC.exe）。安装后重试：")
        print("        winget install --id JRSoftware.InnoSetup -e")
        print("        或下载 https://jrsoftware.org/isdl.php")
        print(f"[build] 脚本已就绪：installer/kwey.iss（版本 {version}）")
        return 2
    cmd = [iscc, f"/DMyAppVersion={version}", str(ROOT / "installer" / "kwey.iss")]
    print("[build]", " ".join(cmd))
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        print("[build] 安装包编译失败")
        return result.returncode
    setup = ROOT / "release" / f"Kwey-{version}-win64-setup.exe"
    print(f"[build] 安装包: {setup} ({setup.stat().st_size / 1024 / 1024:.1f} MB)" if setup.is_file() else "[build] 未找到安装包产物")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="打包 Kwey 桌面版")
    parser.add_argument("--console", action="store_true", help="保留控制台（调试用）")
    parser.add_argument("--dist", default=DEFAULT_DIST, help=f"产物目录，默认 {DEFAULT_DIST}")
    parser.add_argument("--clean", action="store_true", help="丢弃 PyInstaller 缓存重新分析")
    parser.add_argument("--installer", action="store_true", help="编译 Inno Setup 安装包")
    parser.add_argument("--skip-build", action="store_true", help="复用已有 release/Kwey")
    parser.add_argument("--no-zip", action="store_true", help="不生成便携 zip")
    parser.add_argument("--sign-key", default="", help="发布签名私钥（hex seed）；缺省读 KWEY_SIGN_KEY 或 release-signing.key")
    args = parser.parse_args()

    version = project_version()
    print(f"[build] Kwey {version}")

    if not args.skip_build:
        env = dict(os.environ)
        env["KWEY_CONSOLE"] = "1" if args.console else "0"
        # 可选增强（失败自动降级）：前端压缩 bundle、关键模块原生编译
        run_native_build()
        static_pkg = prepare_static_pkg()
        if static_pkg:
            env["KWEY_STATIC_PKG"] = str(static_pkg)
        cmd = [
            sys.executable, "-m", "PyInstaller", "kwey.spec",
            "--noconfirm", "--distpath", args.dist, "--workpath", "build",
        ]
        if args.clean:
            cmd.append("--clean")
        print("[build]", " ".join(cmd))
        result = subprocess.run(cmd, cwd=ROOT, env=env)
        if result.returncode != 0:
            print("[build] 打包失败")
            return result.returncode

    exe = (ROOT / args.dist / "Kwey" / bundle_exe_name()).resolve()
    if not exe.is_file():
        print(f"[build] 未找到产物: {exe}")
        return 1

    print(f"[build] 产物: {exe}")
    size_mb = sum(f.stat().st_size for f in exe.parent.rglob("*") if f.is_file()) / 1024 / 1024
    print(f"[build] 体积: {size_mb:.1f} MB")

    # 自检：冻结包里的资源与桌面壳依赖是否齐备
    diag = subprocess.run([str(exe), "--diag"], capture_output=True, text=True, timeout=180)
    try:
        info = json.loads(diag.stdout[diag.stdout.index("{"):])
    except (ValueError, json.JSONDecodeError):
        print("[build] 自检输出无法解析，请手工运行 Kwey.exe --diag")
        return 1

    win = sys.platform == "win32"
    checks: dict[str, bool] = {
        "static": info["static"]["exists"] and info["static"]["index_html"],
    }
    if win:
        checks.update({
            "webview": info["webview"]["ok"],
            "edgechromium": info["edgechromium"]["ok"],
            "clr": info["clr"]["ok"],
        })
    optional = {
        "webview": (info.get("webview") or {}).get("ok", False),
        "sqlite_vec": (info.get("sqlite_vec") or {}).get("ok", False),
        "onnxruntime": (info.get("onnxruntime") or {}).get("ok", False),
        "embed_model": (info.get("embed_model") or {}).get("ok", False),
        "docx": (info.get("docx") or {}).get("ok", False),
        "rapidocr": (info.get("rapidocr") or {}).get("ok", False),
        "cv2": (info.get("cv2") or {}).get("ok", False),
    }
    for name, ok in checks.items():
        print(f"[build] {name:14s} {'OK' if ok else 'FAIL'}")
    for name, ok in optional.items():
        print(f"[build] {name:14s} {'OK' if ok else '缺失（对应增强功能不可用/降级）'}")
    if not all(checks.values()):
        print("[build] 自检未通过：该产物在目标机器上可能无法启动")
        return 1

    artifacts: list[Path] = []
    if not args.no_zip:
        archive = ROOT / args.dist / release_archive_name(version)
        artifacts.append(make_archive(exe.parent, archive))

    if args.installer:
        code = build_installer(version)
        if code != 0:
            return code
        setup = ROOT / args.dist / f"Kwey-{version}-win64-setup.exe"
        if setup.is_file():
            artifacts.append(setup)

    sign_key = resolve_sign_key(args.sign_key)
    if sign_key and artifacts:
        if sign_release(artifacts, sign_key) != 0:
            return 1
    elif sign_key:
        print("[build] 未生成便携归档/安装包，跳过签名")
    else:
        print("[build] 警告：未找到发布签名私钥（--sign-key / KWEY_SIGN_KEY / release-signing.key），产物未签名。")
        print("[build] 发布前请运行 tools/release_sign.py keygen 并把公钥填入 app/update_trust.py；否则更新器会拒绝展示下载。")

    exe_name = bundle_exe_name()
    print(f"[build] 完成。分发时请整目录打包（{exe_name} 与 _internal 必须同级），或用 --installer 出安装包。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
