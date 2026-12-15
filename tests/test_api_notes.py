"""T05 笔记/文件树 API 集成测试（统一 {code,data,message} 结构）。"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.agent import journal
from app.api.routes_notes import MAX_EMBED_DEPTH

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _body(resp):
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert set(payload.keys()) >= {"code", "data", "message"}
    return payload


class TestNoteCrud:
    def test_get_note(self, client):
        payload = _body(client.get("/api/note", params={"path": "欢迎.md"}))
        data = payload["data"]
        assert data["title"] == "欢迎"
        assert "frontmatter" in data and "content" in data and "mtime" in data
        assert data["frontmatter"]["自定义"] == "保留我"

    def test_get_note_404(self, client):
        resp = client.get("/api/note", params={"path": "ghost.md"})
        assert resp.status_code == 404
        assert resp.json()["code"] == 404

    def test_create_read_update_delete(self, client):
        # create
        payload = _body(client.post("/api/note", json={"path": "notes/测试笔记.md", "content": "# 测试"}))
        assert payload["data"]["path"] == "notes/测试笔记.md"
        # duplicate → 409
        resp = client.post("/api/note", json={"path": "notes/测试笔记.md"})
        assert resp.status_code == 409
        # update with mtime optimistic lock
        note = _body(client.get("/api/note", params={"path": "notes/测试笔记.md"}))["data"]
        payload = _body(client.put("/api/note", json={
            "path": "notes/测试笔记.md",
            "content": "# 改过",
            "frontmatter": note["frontmatter"],
            "base_mtime": note["mtime"],
        }))
        assert payload["data"]["updated"] is True
        # conflict → 409
        resp = client.put("/api/note", json={
            "path": "notes/测试笔记.md", "content": "x",
            "frontmatter": {}, "base_mtime": 1.0,
        })
        assert resp.status_code == 409
        # delete → trash
        payload = _body(client.delete("/api/note", params={"path": "notes/测试笔记.md"}))
        assert payload["data"]["trash_path"].startswith(".trash/")

    def test_update_partial_frontmatter_keeps_created(self, client):
        """回归：更新时传入的新属性块缺少 created，原有的创建时间不能被清掉。"""
        path = "notes/回归.md"
        _body(client.post("/api/note", json={"path": path, "content": "# 回归"}))
        before = _body(client.get("/api/note", params={"path": path}))["data"]["frontmatter"]
        assert before["created"]

        # 只传部分属性（没有 created）：属性以传入的为准，created 沿用原值
        _body(client.put("/api/note", json={
            "path": path, "content": "# 改过", "frontmatter": {"title": "部分属性"},
        }))
        after = _body(client.get("/api/note", params={"path": path}))["data"]
        assert after["content"] == "# 改过"
        assert after["frontmatter"]["title"] == "部分属性"
        assert after["frontmatter"]["created"] == before["created"]
        assert after["frontmatter"]["updated"]

        # 调用方显式传入 created 时，以传入值为准
        _body(client.put("/api/note", json={
            "path": path, "content": "# 再改",
            "frontmatter": {"created": "2020-01-01T00:00:00+08:00"},
        }))
        again = _body(client.get("/api/note", params={"path": path}))["data"]["frontmatter"]
        assert again["created"] == "2020-01-01T00:00:00+08:00"

    def test_resolve(self, client):
        data = _body(client.get("/api/note/resolve", params={"target": "2026计划"}))["data"]
        assert data["exists"] is True
        assert data["path"] == "notes/读书/2026计划.md"
        data2 = _body(client.get("/api/note/resolve", params={"target": "不存在"}))["data"]
        assert data2["exists"] is False

    def test_render(self, client):
        data = _body(client.get("/api/note/render", params={"path": "欢迎.md"}))["data"]
        assert "kwey-wikilink" in data["html"]
        assert "kwey-tag" in data["html"]

    def test_embed(self, client):
        data = _body(client.get("/api/note/embed", params={"path": "notes/读书/2026计划.md"}))["data"]
        assert data["exists"] is True
        assert "<h1>" in data["html"] or "<h2>" in data["html"]
        data2 = _body(client.get("/api/note/embed", params={"path": "ghost.md"}))["data"]
        assert data2["exists"] is False

    def test_embed_image(self, client):
        data = _body(client.get("/api/note/embed", params={"path": "attachments/pic.png"}))["data"]
        assert "<img" in data["html"]


class TestFiles:
    def test_create_note_dedup(self, client):
        data = _body(client.post("/api/files/create-note", json={"dir": "notes", "name": "自动命名"}))["data"]
        assert data["path"] == "notes/自动命名.md"
        data2 = _body(client.post("/api/files/create-note", json={"dir": "notes", "name": "自动命名"}))["data"]
        assert data2["path"] == "notes/自动命名 (1).md"

    def test_create_dir(self, client):
        data = _body(client.post("/api/files/create-dir", json={"dir": "", "name": "新目录"}))["data"]
        assert data["path"] == "新目录"

    def test_rename_rewrites_links(self, client):
        data = _body(client.post("/api/files/rename", json={
            "path": "notes/读书/2026计划.md", "new_name": "新年计划",
        }))["data"]
        assert data["new_path"] == "notes/读书/新年计划.md"
        assert data["rewritten_links"] >= 1
        # 引用方已更新
        note = _body(client.get("/api/note", params={"path": "欢迎.md"}))["data"]
        assert "[[新年计划]]" in note["content"]

    def test_move(self, client):
        client.post("/api/files/create-note", json={"dir": "", "name": "待移动"})
        data = _body(client.post("/api/files/move", json={"path": "待移动.md", "new_dir": "notes/工作"}))["data"]
        assert data["new_path"] == "notes/工作/待移动.md"

    def test_tree(self, client):
        tree = _body(client.get("/api/tree"))["data"]
        names = {e["name"] for e in tree}
        assert "欢迎.md" in names and "notes" in names
        assert ".kwey" not in names

    def test_delete_dir_confirm(self, client):
        resp = client.delete("/api/files/dir", params={"path": "notes/工作"})
        assert resp.status_code == 409  # 非空目录未确认
        data = _body(client.delete("/api/files/dir", params={"path": "notes/工作", "confirm": 1}))["data"]
        assert data["trash_path"].startswith(".trash/")


class TestWikilinkSourceAndEmbedGuard:
    def test_resolve_source_prefers_same_folder(self, client):
        _body(client.post("/api/note", json={"path": "notes/a/dup.md", "content": "# A"}))
        _body(client.post("/api/note", json={"path": "notes/b/dup.md", "content": "# B"}))
        _body(client.post("/api/note", json={"path": "notes/b/x.md", "content": "[[dup]]"}))

        with_source = _body(client.get(
            "/api/note/resolve", params={"target": "dup", "source": "notes/b/x.md"}
        ))["data"]
        assert with_source["exists"] is True
        assert with_source["path"] == "notes/b/dup.md"

        # 缺省 source 保持旧的全局 basename 解析（排序靠前者）。
        global_hit = _body(client.get("/api/note/resolve", params={"target": "dup"}))["data"]
        assert global_hit["path"] == "notes/a/dup.md"

    def test_embed_cycle_depth_bounded(self, client):
        _body(client.post("/api/note", json={"path": "a.md", "content": "![[b]]"}))
        _body(client.post("/api/note", json={"path": "b.md", "content": "![[a]]"}))

        path = "a.md"
        depth = 0
        while True:
            data = _body(client.get(
                "/api/note/embed", params={"path": path, "depth": depth, "source": path}
            ))["data"]
            if "嵌套层级过深" in data["html"]:
                break
            assert depth <= MAX_EMBED_DEPTH
            match = re.search(r'class="kwey-embed[^"]*"\s+data-target="([^"]+)"', data["html"])
            assert match, data["html"]
            resolved = _body(client.get(
                "/api/note/resolve", params={"target": match.group(1), "source": path}
            ))["data"]
            assert resolved["exists"] is True
            path = resolved["path"]
            depth += 1
            assert depth <= MAX_EMBED_DEPTH + 1

        # 第 MAX_EMBED_DEPTH + 1 层返回占位（不递归、不抛错）。
        assert depth == MAX_EMBED_DEPTH + 1
        assert data["exists"] is True

        # 直接构造超深请求也不 500/不递归。
        direct = _body(client.get(
            "/api/note/embed", params={"path": "a.md", "depth": 999}
        ))["data"]
        assert "嵌套层级过深" in direct["html"]

    def test_ui_delete_journals_local_ui(self, client, vault_dir):
        _body(client.post("/api/note", json={"path": "notes/待删.md", "content": "# 待删"}))
        payload = _body(client.delete("/api/note", params={"path": "notes/待删.md"}))
        assert payload["data"]["trash_path"].startswith(".trash/")

        entries = journal.recent(vault_dir, limit=10)
        assert any(
            e.get("action") == "delete"
            and e.get("name") == "local-ui"
            and e.get("path") == "notes/待删.md"
            for e in entries
        )

    def test_shortest_disambiguating_path_helper(self, tmp_path):
        node = shutil.which("node")
        if not node:
            pytest.skip("node 不可用，跳过 JS 纯函数单测")

        module = tmp_path / "link-hint.mjs"
        module.write_text(
            (PROJECT_ROOT / "static" / "js" / "link-hint.js").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        check = tmp_path / "check.mjs"
        check.write_text(
            "import { shortestDisambiguatingPath } from './link-hint.mjs';\n"
            "const dup = ['notes/a/dup.md', 'notes/b/dup.md'];\n"
            "const get = shortestDisambiguatingPath('notes/b/dup.md', dup);\n"
            "if (get !== 'notes/b/dup') { console.error('dup:', get); process.exit(1); }\n"
            "const unique = shortestDisambiguatingPath('notes/a/solo.md', ['notes/a/solo.md']);\n"
            "if (unique !== 'solo') { console.error('unique:', unique); process.exit(1); }\n"
            "const root = shortestDisambiguatingPath('dup.md', ['dup.md', 'notes/b/dup.md']);\n"
            "if (root !== 'dup') { console.error('root:', root); process.exit(1); }\n",
            encoding="utf-8",
        )
        proc = subprocess.run([node, str(check)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr


class TestSystem:
    def test_health(self, client):
        data = _body(client.get("/api/health"))["data"]
        assert data["status"] == "ok"
        assert data["indexed"] == 3

    def test_vault_info(self, client):
        data = _body(client.get("/api/vault/info"))["data"]
        assert data["note_count"] == 3

    def test_settings_roundtrip(self, client):
        data = _body(client.put("/api/settings", json={"theme": "dark"}))["data"]
        assert data["theme"] == "dark"
        data2 = _body(client.get("/api/settings"))["data"]
        assert data2["theme"] == "dark"
        resp = client.put("/api/settings", json={"theme": "blue"})
        assert resp.status_code == 400

    def test_fonts_setting_merge(self, client):
        """字号按子键合并：只改一个区域时不能丢其它区域的默认值。"""
        data = _body(client.put("/api/settings", json={"fonts": {"ui": 16}}))["data"]
        assert data["fonts"]["ui"] == 16
        assert data["fonts"]["editor"] == 15  # 默认保留

        data2 = _body(client.put("/api/settings", json={"fonts": {"chat": 15}}))["data"]
        assert data2["fonts"]["ui"] == 16
        assert data2["fonts"]["chat"] == 15
        assert data2["fonts"]["sidebar"] == 13

    def test_attachment_upload_and_serve(self, client):
        resp = client.post(
            "/api/attachments",
            files={"file": ("上传.png", b"\x89PNGdata", "image/png")},
        )
        data = _body(resp)["data"]
        assert data["path"].startswith("attachments/")
        served = client.get(f"/file/{data['path']}")
        assert served.status_code == 200
        served2 = client.get(f"/attachments/{data['path'].split('/', 1)[1]}")
        assert served2.status_code == 200

    def test_traversal_blocked(self, client):
        resp = client.get("/api/note", params={"path": "../secret.md"})
        assert resp.status_code in (400, 404)
