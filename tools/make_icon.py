"""生成 Kwey 应用图标（多尺寸 .ico）。

源图：``static/icons/kwey-appicon.svg``（深色圆角底 + 青色 K/W 标志），
已渲染为 ``static/icons/kwey.png``。本脚本把源 PNG 规整为 256 并生成
16~256 七档 ICO，供窗口、安装包与 favicon 共用。

用法：python tools/make_icon.py  → static/icons/kwey.ico / kwey.png
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

SIZES = [16, 24, 32, 48, 64, 128, 256]


def main() -> int:
    out = Path(__file__).resolve().parent.parent / "static" / "icons"
    png = out / "kwey.png"
    if not png.is_file():
        print(f"缺少源图 {png}；请先从 static/icons/kwey-appicon.svg 渲染")
        return 1
    img = Image.open(png).convert("RGBA")
    img.resize((256, 256), Image.LANCZOS).save(png)
    ico = out / "kwey.ico"
    img.resize((256, 256), Image.LANCZOS).save(
        ico, format="ICO", sizes=[(s, s) for s in SIZES]
    )
    print(f"written {ico} ({ico.stat().st_size} bytes) + {png.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())