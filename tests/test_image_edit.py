"""图片基础编辑（旋转/翻转/裁剪/缩放/另存）与本地 OCR 的 API 集成测试。"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

Image = pytest.importorskip("PIL.Image", reason="Pillow 未安装")


def _make_png(path: Path, size=(100, 60), color=(200, 30, 30)) -> None:
    from PIL import Image as PILImage

    path.parent.mkdir(parents=True, exist_ok=True)
    PILImage.new("RGB", size, color).save(path, format="PNG")


def _size(path: Path):
    from PIL import Image as PILImage

    with PILImage.open(path) as im:
        return im.size


@pytest.fixture
def png_file(vault_dir: Path) -> Path:
    target = vault_dir / "attachments" / "edit.png"
    _make_png(target)
    return target


def test_rotate_overwrites_with_backup(client, vault_dir: Path, png_file: Path):
    res = client.get("/api/preview", params={"path": "attachments/edit.png"})
    mtime = res.json()["data"]["mtime"]
    res = client.post(
        "/api/image/transform",
        json={"path": "attachments/edit.png", "op": "rotate", "params": {"angle": 90}, "base_mtime": mtime},
    )
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert _size(png_file) == (60, 100)
    assert data["backup"].startswith(".kwey/backups/")
    assert (vault_dir / data["backup"]).is_file()


def test_flip_and_resize(client, png_file: Path):
    res = client.post(
        "/api/image/transform",
        json={"path": "attachments/edit.png", "op": "flip", "params": {"direction": "horizontal"}},
    )
    assert res.status_code == 200, res.text
    res = client.post(
        "/api/image/transform",
        json={"path": "attachments/edit.png", "op": "resize", "params": {"width": 50}},
    )
    assert res.status_code == 200, res.text
    assert _size(png_file) == (50, 30)


def test_crop(client, png_file: Path):
    res = client.post(
        "/api/image/transform",
        json={"path": "attachments/edit.png", "op": "crop", "params": {"x": 10, "y": 10, "width": 30, "height": 20}},
    )
    assert res.status_code == 200, res.text
    assert _size(png_file) == (30, 20)


def test_crop_out_of_bounds_rejected(client, png_file: Path):
    res = client.post(
        "/api/image/transform",
        json={"path": "attachments/edit.png", "op": "crop", "params": {"x": 90, "y": 0, "width": 30, "height": 20}},
    )
    assert res.status_code == 400
    assert _size(png_file) == (100, 60)  # 失败不写盘


def test_invalid_op_and_params(client, png_file: Path):
    res = client.post("/api/image/transform", json={"path": "attachments/edit.png", "op": "blur"})
    assert res.status_code == 400
    res = client.post(
        "/api/image/transform",
        json={"path": "attachments/edit.png", "op": "rotate", "params": {"angle": 45}},
    )
    assert res.status_code == 400
    res = client.post(
        "/api/image/transform",
        json={"path": "attachments/edit.png", "op": "resize", "params": {"width": 99999}},
    )
    assert res.status_code == 400


def test_transform_mtime_conflict(client, png_file: Path):
    res = client.post(
        "/api/image/transform",
        json={"path": "attachments/edit.png", "op": "rotate", "params": {"angle": 90}, "base_mtime": 1.0},
    )
    assert res.status_code == 409


def test_transform_save_as_keeps_original(client, vault_dir: Path, png_file: Path):
    res = client.post(
        "/api/image/transform",
        json={
            "path": "attachments/edit.png",
            "op": "rotate",
            "params": {"angle": 90},
            "save_as": "attachments/edit-旋转.png",
        },
    )
    assert res.status_code == 200, res.text
    new_rel = res.json()["data"]["path"]
    assert new_rel == "attachments/edit-旋转.png"
    assert _size(vault_dir / new_rel) == (60, 100)
    assert _size(png_file) == (100, 60)  # 原图不变


def test_transform_rejects_gif_and_svg(client, vault_dir: Path):
    from PIL import Image as PILImage

    gif = vault_dir / "attachments" / "a.gif"
    PILImage.new("RGB", (10, 10)).save(gif, format="GIF")
    res = client.post(
        "/api/image/transform",
        json={"path": "attachments/a.gif", "op": "rotate", "params": {"angle": 90}},
    )
    assert res.status_code == 400
    res = client.post(
        "/api/image/transform",
        json={"path": "attachments/没有.png", "op": "rotate", "params": {"angle": 90}},
    )
    assert res.status_code == 404


def test_ocr_and_cache(client, vault_dir: Path):
    pytest.importorskip("rapidocr_onnxruntime", reason="RapidOCR 未安装")
    from PIL import Image as PILImage, ImageDraw, ImageFont

    target = vault_dir / "attachments" / "ocr.png"
    im = PILImage.new("RGB", (400, 120), "white")
    draw = ImageDraw.Draw(im)
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    if not font_path.is_file():
        pytest.skip("无可用中文字体，跳过 OCR 渲染样例")
    font = ImageFont.truetype(str(font_path), 40)
    draw.text((20, 30), "Kwey OCR 2026", fill="black", font=font)
    im.save(target)

    res = client.post("/api/image/ocr", json={"path": "attachments/ocr.png"})
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["line_count"] >= 1
    assert "Kwey" in data["text"]
    assert data["cached"] is False

    res = client.post("/api/image/ocr", json={"path": "attachments/ocr.png"})
    assert res.json()["data"]["cached"] is True

    # refresh=True 绕过缓存
    res = client.post("/api/image/ocr", json={"path": "attachments/ocr.png", "refresh": True})
    assert res.json()["data"]["cached"] is False


def test_ocr_missing_file(client):
    res = client.post("/api/image/ocr", json={"path": "attachments/没有.png"})
    assert res.status_code == 404