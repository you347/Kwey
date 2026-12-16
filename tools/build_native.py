"""可选：把关键 Python 模块编译为原生扩展（反编译成本大幅上升）。

发布面对策之三：PyInstaller 的 PYZ 字节码可被 pyinstxtractor + pycdc 还原出
接近源码的代码；把信任根/签名、核心算法等模块编译成 .pyd 原生扩展后，
字节码层面不再存在。kwey.spec 读 build/native/manifest.json：
    - 对应模块从 PYZ 排除；
    - .pyd 作为 binaries 放进 _internal/<包路径>/。

用法：
    python tools/build_native.py            # 有产物且未过期则跳过
    python tools/build_native.py --force    # 强制重编

模块选择原则（手工维护）：
    - 自包含：只依赖标准库 / 本包内纯 Python 模块；
    - 高价值：信任根、签名验签、核心算法；
    - 编译失败自动回退字节码（manifest 不收录，打包不排除）。

前置（Windows 二选一）：
    - MSVC：安装 Visual Studio Build Tools（C++ 生成工具）；
    - MinGW：无 MSVC 时本脚本传 --mingw64，Nuitka 自动下载 winlibs gcc。
前置（通用）：pip install nuitka
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "native"

# 信任根与签名（授权/验签关键路径）+ 核心算法（链接图 / wikilink 解析 / 记忆评分）
NATIVE_MODULES = [
    "app.update_trust",
    "app.update_sign",
    "app.parser.wikilink",
    "app.index.linkgraph",
    "app.memory.store_model",
]


def module_source(mod: str) -> Path:
    return ROOT.joinpath(*mod.split(".")).with_suffix(".py")


def dest_pyd(mod: str) -> Path:
    return OUT.joinpath(*mod.split(".")).with_suffix(".pyd")


def usable_msvc() -> bool:
    """cl.exe 存在且带 Windows SDK（Nuitka 要求；只有编译器没有 SDK 不可用）。"""
    if shutil.which("cl") is None:
        return False
    # Nuitka 报错特征：需要 Windows SDK。简单探测 Kits 下是否有 Include 目录
    kits = Path(os.environ.get("ProgramFiles(x86)", "")) / "Windows Kits" / "10" / "Include"
    return kits.is_dir() and any(kits.iterdir())


def nuitka_available() -> bool:
    try:
        import nuitka  # noqa: F401
        return True
    except ImportError:
        return False


def compile_module(mod: str, force: bool = False) -> Path | None:
    src = module_source(mod)
    if not src.is_file():
        print(f"[native] 源文件不存在，跳过: {mod}")
        return None
    target = dest_pyd(mod)
    if target.is_file() and not force and target.stat().st_mtime >= src.stat().st_mtime:
        print(f"[native] 产物已存在且较新，跳过: {mod}")
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    out_dir = target.parent
    cmd = [
        sys.executable, "-m", "nuitka",
        "--mode=module", str(src),   # Nuitka 4：模式用 --mode=module，主参数为源文件路径
        f"--output-dir={out_dir}",
        "--nofollow-imports",        # 模块模式：依赖运行时 import，不展开编译依赖树
        "--remove-output",           # 清理中间 .c/.cpp 与 build 目录
    ]
    if sys.platform == "win32" and not usable_msvc():
        # 本机 VS BuildTools 缺 Windows SDK 时改用 zig（Nuitka 自动下载 ziglang）
        cmd += ["--zig", "--assume-yes-for-downloads"]
    print("[native]", " ".join(cmd))
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        print(f"[native] 编译失败（该模块回退字节码）: {mod}")
        # 清理失败残留的 .build 目录，避免下次编译被旧中间产物干扰
        for stale in out_dir.glob("*.build"):
            shutil.rmtree(stale, ignore_errors=True)
        return None

    # Nuitka 4 产物带 ABI 标签（如 update_trust.cp314-win_amd64.pyd），按扩展名匹配
    suffix = ".pyd" if sys.platform == "win32" else ".so"
    produced = next(
        (p for p in sorted(out_dir.glob(f"*{suffix}"))
         if p.stem.split(".")[0] == mod.split(".")[-1]),
        None,
    )
    if produced is None:
        print(f"[native] 未找到编译产物: {mod}")
        return None
    if produced != target:
        if target.exists():
            target.unlink()
        produced.replace(target)
    print(f"[native] 完成: {mod} -> {target.relative_to(ROOT)}")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description="关键模块原生编译（可选，失败自动回退字节码）")
    parser.add_argument("--force", action="store_true", help="忽略已有产物强制重编")
    parser.add_argument("--status", action="store_true", help="只查看当前 manifest，不编译")
    args = parser.parse_args()

    manifest_path = OUT / "manifest.json"
    if args.status:
        if manifest_path.is_file():
            print(manifest_path.read_text(encoding="utf-8"))
        else:
            print("（无 manifest：原生编译未启用）")
        return 0

    if not nuitka_available():
        print("[native] 未安装 Nuitka：pip install nuitka 后重试；本次打包对应模块回退字节码。")
        return 0

    started = time.time()
    entries = []
    for mod in NATIVE_MODULES:
        pyd = compile_module(mod, force=args.force)
        if pyd is not None:
            entries.append({
                "module": mod,
                "file": str(pyd.relative_to(ROOT)),
                "dest": pyd.parent.relative_to(OUT).as_posix() + "/",
            })
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps({"modules": entries, "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[native] manifest: {entries and len(entries)}/{len(NATIVE_MODULES)} 个模块，耗时 {time.time() - started:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
