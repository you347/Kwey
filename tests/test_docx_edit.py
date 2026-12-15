"""docx 应用内编辑写回：读取/往返/409/格式与路径校验/消毒/自动备份。"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

docx = pytest.importorskip("docx", reason="python-docx 未安装")


def _make_docx(path: Path) -> None:
    document = docx.Document()
    document.add_heading("原始标题", level=1)
    document.add_paragraph("原始正文内容")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "甲"
    table.cell(0, 1).text = "乙"
    path.parent.mkdir(parents=True, exist_ok=True)
    # 先存内存再落盘：python-docx 1.2 的 Document.save(路径) 在对象被 GC 前会持有
    # 写句柄，Windows 上紧随其后的 os.replace 覆盖会报 WinError 5。
    buf = io.BytesIO()
    document.save(buf)
    path.write_bytes(buf.getvalue())


def _extract_text(path: Path) -> str:
    import mammoth

    with path.open("rb") as fh:
        return mammoth.extract_raw_text(fh).value or ""


@pytest.fixture
def docx_file(vault_dir: Path) -> Path:
    target = vault_dir / "attachments" / "报告.docx"
    _make_docx(target)
    return target


def test_read_docx_returns_html_and_mtime(client, docx_file: Path):
    res = client.get("/api/docx", params={"path": "attachments/报告.docx"})
    assert res.status_code == 200
    data = res.json()["data"]
    assert "原始标题" in data["html"]
    assert "原始正文内容" in data["html"]
    assert data["mtime"] > 0
    assert data["size"] == docx_file.stat().st_size


def test_read_docx_rejects_other_formats(client):
    res = client.get("/api/docx", params={"path": "欢迎.md"})
    assert res.status_code == 415


def test_write_docx_roundtrip_and_backup(client, vault_dir: Path, docx_file: Path):
    res = client.get("/api/docx", params={"path": "attachments/报告.docx"})
    mtime = res.json()["data"]["mtime"]
    html = (
        '<article class="kwey-doc"><h2>新标题</h2>'
        "<p>改写后的<strong>加粗</strong>正文</p>"
        "<ul><li>条目一</li><li>条目二</li></ul>"
        "<table><tbody><tr><td>新单元格</td></tr></tbody></table></article>"
    )
    res = client.put(
        "/api/docx",
        json={"path": "attachments/报告.docx", "html": html, "base_mtime": mtime},
    )
    assert res.status_code == 200, res.text
    data = res.json()["data"]
    assert data["updated"] is True

    # 备份落在 .kwey/backups/，内容为原始文件
    backup_rel = data["backup"]
    assert backup_rel.startswith(".kwey/backups/")
    backup_abs = vault_dir / backup_rel
    assert backup_abs.is_file()
    assert "原始正文内容" in _extract_text(backup_abs)

    # 新文件内容已替换，且可由 mammoth 重新解析
    text = _extract_text(docx_file)
    assert "新标题" in text
    assert "改写后的加粗正文" in text.replace("\n", "") or "改写后的" in text
    assert "条目一" in text
    assert "新单元格" in text
    assert "原始正文内容" not in text

    # 预览缓存按 mtime 失效，重新转换能看到新内容
    res = client.get("/api/preview", params={"path": "attachments/报告.docx"})
    assert res.status_code == 200
    assert "新标题" in res.json()["data"]["html"]


def test_write_docx_mtime_conflict(client, docx_file: Path):
    res = client.put(
        "/api/docx",
        json={"path": "attachments/报告.docx", "html": "<p>x</p>", "base_mtime": 1.0},
    )
    assert res.status_code == 409


def test_write_docx_404_and_415(client):
    res = client.put("/api/docx", json={"path": "attachments/没有.docx", "html": "<p>x</p>"})
    assert res.status_code == 404
    res = client.put("/api/docx", json={"path": "欢迎.md", "html": "<p>x</p>"})
    assert res.status_code == 415
    res = client.put("/api/docx", json={"path": "../外面.docx", "html": "<p>x</p>"})
    assert res.status_code == 400


def test_write_docx_sanitizes_active_content(client, docx_file: Path):
    html = (
        "<p>正常文本</p><script>alert(1)</script>"
        '<p onclick="alert(2)">带事件</p>'
        '<img src="x" onerror="alert(3)">'
    )
    res = client.put("/api/docx", json={"path": "attachments/报告.docx", "html": html})
    assert res.status_code == 200, res.text
    res = client.get("/api/preview", params={"path": "attachments/报告.docx", "refresh": 1})
    html_out = res.json()["data"]["html"]
    assert "<script" not in html_out
    assert "onclick" not in html_out
    assert "onerror" not in html_out
    assert "正常文本" in html_out


def test_write_docx_empty_html_produces_valid_document(client, docx_file: Path):
    res = client.put("/api/docx", json={"path": "attachments/报告.docx", "html": ""})
    assert res.status_code == 200, res.text
    # 空内容也必须是合法 docx（可被重新打开）
    docx.Document(str(docx_file))


def test_open_external_invokes_system_handler(client, docx_file: Path, monkeypatch):
    import app.api.routes_system as routes_system

    opened = []
    if routes_system.sys.platform == "win32":
        monkeypatch.setattr(routes_system.os, "startfile", lambda p: opened.append(p), raising=False)
    else:
        monkeypatch.setattr(
            routes_system.subprocess, "Popen", lambda args, **kw: opened.append(args), raising=False
        )
    res = client.post("/api/system/open-external", json={"path": "attachments/报告.docx"})
    assert res.status_code == 200, res.text
    assert opened, "应调用系统打开接口"


def test_open_external_rejects_missing_and_traversal(client):
    res = client.post("/api/system/open-external", json={"path": "attachments/没有.docx"})
    assert res.status_code == 404
    res = client.post("/api/system/open-external", json={"path": "../x.docx"})
    assert res.status_code == 400
    res = client.post("/api/system/open-external", json={"path": ".kwey/index.db"})
    assert res.status_code == 400


def test_open_external_directory_and_reveal(client, docx_file: Path, monkeypatch):
    """文件夹直接打开；文件 reveal=True 走资源管理器定位选中。"""
    import app.api.routes_system as routes_system

    calls = []
    monkeypatch.setattr(
        routes_system.os, "startfile", lambda p: calls.append(("startfile", p)), raising=False
    )
    monkeypatch.setattr(
        routes_system.subprocess, "Popen", lambda args, **kw: calls.append(("popen", args)), raising=False
    )

    res = client.post("/api/system/open-external", json={"path": "attachments"})
    assert res.status_code == 200, res.text
    assert res.json()["data"]["reveal"] is False
    assert calls, "目录应交给系统资源管理器打开"

    calls.clear()
    res = client.post("/api/system/open-external", json={"path": "attachments/报告.docx", "reveal": True})
    assert res.status_code == 200, res.text
    assert res.json()["data"]["reveal"] is True
    assert calls, "reveal 应调用资源管理器定位"
    if routes_system.sys.platform == "win32":
        assert calls[0][0] == "popen"
        assert "explorer" in calls[0][1][0].lower()
        assert "/select" in calls[0][1][1].lower()


def test_open_external_missing_directory(client):
    res = client.post("/api/system/open-external", json={"path": "attachments/没有这个目录"})
    assert res.status_code == 404


def test_upload_size_limit(client, monkeypatch):
    import app.api.routes_system as routes_system

    monkeypatch.setattr(routes_system, "MAX_UPLOAD_BYTES", 16)
    res = client.post(
        "/api/attachments",
        files={"file": ("big.bin", io.BytesIO(b"x" * 64), "application/octet-stream")},
    )
    assert res.status_code == 413
    # 未超限的正常上传不受影响
    res = client.post(
        "/api/attachments",
        files={"file": ("ok.bin", io.BytesIO(b"x" * 8), "application/octet-stream")},
    )
    assert res.status_code == 200