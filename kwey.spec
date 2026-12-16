# -*- mode: python ; coding: utf-8 -*-
"""Kwey PyInstaller 打包配置（onedir 单目录）。

用法：
    python -m PyInstaller kwey.spec --noconfirm

产物：
    dist/Kwey/Kwey.exe          # 双击即桌面模式
    dist/Kwey/Kwey.exe --server --port 17630

为什么用 onedir 而不是 onefile：
- onefile 每次启动都要把上百 MB 解压到临时目录，冷启动 5~10s，杀软还会重复扫；
- pythonnet / WebView2 依赖真实 DLL 路径，onefile 的临时目录更容易踩坑。

console=False（窗口化）时没有控制台，main.py 会把 stdout/stderr 重定向到
%LOCALAPPDATA%\\Kwey\\logs\\kwey.log；调试构建可设环境变量 KWEY_CONSOLE=1。
"""

import json
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

# uvicorn 的协议实现（h11/httptools、websockets/wsproto、lifespan）全是运行时
# 按名字加载的，静态分析看不到，必须显式收集。
hiddenimports = collect_submodules("uvicorn")
# RapidOCR 的检测/识别/方向分类子模块（ch_ppocr_v3_det 等）由引擎按 config.yaml
# 里的名字动态 import，静态分析看不到，必须全量收集，否则冻结包报
# "module 'ch_ppocr_v3_det' has no attribute 'TextDetector'"
hiddenimports += collect_submodules("rapidocr_onnxruntime")
hiddenimports += [
    # 运行期才 import 的可选能力
    "reportlab.pdfbase.cidfonts",
    "reportlab.pdfbase.ttfonts",
    # 语义检索：sqlite-vec 的 vec0/binaries 由三处收集，缺一处运行期就降级
    "sqlite_vec",
    "onnxruntime",
    "numpy",
    # docx 应用内富文本编辑写回（app/viewers/docx_edit.py 运行期 import）
    "docx",
    # 图片本地 OCR：图像解码/几何计算为运行期延迟 import（引擎子模块见上方）
    "cv2",
    "pyclipper",
    "shapely",
    "six",
]
if sys.platform == "win32":
    # pywebview：guilib 在函数内按平台选择实现，Windows 走 winforms + EdgeChromium
    hiddenimports += [
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
        "webview.platforms.mshtml",
        # pythonnet：Python.Runtime.dll 由 hooks-contrib 的 hook-clr 负责收集
        "clr",
        "pythonnet",
    ]
elif sys.platform == "darwin":
    hiddenimports += ["webview.platforms.cocoa"]
else:
    # Linux 桌面依赖系统 WebKitGTK/GTK（python3-gi）；缺失时 main.py 自动回退浏览器模式
    hiddenimports += ["webview.platforms.gtk", "webview.platforms.qt"]

# 发布面收窄：build.py 设 KWEY_STATIC_PKG 时用压缩 bundle 的 static 副本
# （js 已 minify、演示页已剔除）；未设置（开发调试）则原样带源码 static。
_static_src = os.environ.get("KWEY_STATIC_PKG") or "static"
datas = [(_static_src, "static")]
# sqlite_vec.load() 按包内相对路径找 vec0.dll，必须原样带进包
datas += collect_data_files("sqlite_vec", includes=["*.dll"])
# RapidOCR 的 PP-OCRv3 检测/识别/方向分类 ONNX 模型与 config.yaml（约 13MB），
# 按包内相对路径加载，必须完整随包，否则 OCR 在冻结包里不可用
datas += collect_data_files("rapidocr_onnxruntime")
binaries = collect_dynamic_libs("sqlite_vec")
binaries += collect_dynamic_libs("onnxruntime")
binaries += collect_dynamic_libs("cv2")
binaries += collect_dynamic_libs("shapely")

# 本地 embedding 模型：有就内置（离线开箱可用），没有则运行期按需下载
_models = Path("models")
if _models.is_dir() and any(_models.rglob("model.onnx")):
    datas.append(("models", "models"))

excludes = [
    "pytest",
    "_pytest",
    "httpx",
    "tests",
    "tkinter",
    "chromadb",            # 可选向量后端，未安装时自动降级纯 FTS
    "sentence_transformers",
    "weasyprint",
    "test",
]

# 原生编译模块（tools/build_native.py 产出的 manifest）：对应 .py 不进 PYZ 字节码，
# 改由 _internal 下的 .pyd 原生扩展提供——反编译成本大幅上升。pyd 缺失时不排除
# （避免运行期 ImportError），保持字节码回退。
_native_manifest = Path("build/native/manifest.json")
if _native_manifest.is_file():
    _native = json.loads(_native_manifest.read_text(encoding="utf-8"))
    for _entry in _native.get("modules", []):
        _pyd = Path(_entry["file"])
        if not _pyd.is_file():
            print(f"[spec] 原生模块缺失，回退字节码: {_entry['module']}")
            continue
        excludes.append(_entry["module"])
        binaries.append((str(_pyd), _entry["dest"]))

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Kwey",
    icon="static/icons/kwey.ico" if sys.platform == "win32" else None,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,               # UPX 会让部分杀软误报，且对启动速度无益
    console=os.environ.get("KWEY_CONSOLE") == "1",
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Kwey",
)
