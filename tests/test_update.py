"""版本检查：语义化比较、缓存、失败降级、API 契约。"""

from __future__ import annotations

import pytest

from app import update as upd

LEGACY = {"repo": "x/y", "require_signature": False}


class TestVersionCompare:
    def test_parse(self):
        assert upd.parse_version("v0.2.0") == (0, 2, 0)
        assert upd.parse_version("1.10.3-beta.1") == (1, 10, 3)
        assert upd.parse_version("no-version") == (0, 0, 0)

    def test_newer(self):
        assert upd.is_newer("v0.3.0", "0.2.0")
        assert upd.is_newer("1.0.0", "0.99.99")
        assert not upd.is_newer("v0.2.0", "0.2.0")
        assert not upd.is_newer("v0.1.9", "0.2.0")

    def test_current_version_matches_package(self):
        from app import __version__

        assert upd.current_version() == __version__


class TestCheck:
    def setup_method(self):
        upd.reset_cache()

    def test_update_available(self, monkeypatch):
        monkeypatch.setattr(upd, "_fetch_gitee", lambda repo, timeout: {
            "latest": "v9.9.9", "url": "https://example.com/dl", "notes": "新功能", "source": "gitee/release",
        })
        data = upd.check(dict(LEGACY), force=True)
        assert data["ok"] and data["has_update"]
        assert data["latest_version"] == "9.9.9"
        assert data["url"] == "https://example.com/dl"

    def test_already_latest(self, monkeypatch):
        from app import __version__

        monkeypatch.setattr(upd, "_fetch_gitee", lambda repo, timeout: {
            "latest": f"v{__version__}", "url": "", "notes": "", "source": "gitee/tags",
        })
        data = upd.check(dict(LEGACY), force=True)
        assert data["ok"] and not data["has_update"]

    def test_cache_avoids_second_request(self, monkeypatch):
        calls = {"n": 0}

        def fake(repo, timeout):
            calls["n"] += 1
            return {"latest": "v9.0.0", "url": "u", "notes": "", "source": "gitee/release"}

        monkeypatch.setattr(upd, "_fetch_gitee", fake)
        upd.check(dict(LEGACY), force=True)
        upd.check(dict(LEGACY))
        assert calls["n"] == 1
        assert upd.check(dict(LEGACY))["cached"] is True

    def test_network_failure_is_soft(self, monkeypatch):
        monkeypatch.setattr(upd, "_fetch_gitee", lambda repo, timeout: None)
        monkeypatch.setattr(upd, "_fetch_github", lambda repo, timeout: None)
        data = upd.check(dict(LEGACY), force=True)
        assert data["ok"] is False and data["has_update"] is False
        assert "失败" in data["message"]


class TestApi:
    def test_version_endpoint(self, client):
        data = client.get("/api/update/version").json()["data"]
        assert data["version"]

    def test_check_endpoint(self, client, monkeypatch):
        monkeypatch.setattr("app.api.routes_update.check", lambda cfg, force=False: {
            "ok": True, "current": "0.2.0", "latest": "v0.3.0", "has_update": True,
            "url": "https://example.com", "message": "",
        })
        data = client.get("/api/update/check").json()["data"]
        assert data["has_update"] is True
        assert data["app_version"]


# ---------------------------------------------------------------------- 签名校验（批次 B）
def _sign_release_fixture(version: str = "9.9.9", *, artifact: str = None):
    """生成测试用 Ed25519 密钥、产物清单与签名，返回 (info, cfg, fake_get_bytes_map)。"""
    import base64
    import hashlib

    from app.update_sign import public_key_from_seed, sign as ed_sign

    seed = (b"kwey-test-seed-" * 3)[:32]
    public = public_key_from_seed(seed)
    art_name = artifact or f"Kwey-{version}-win64.zip"
    art_bytes = b"fake release artifact bytes"
    digest = hashlib.sha256(art_bytes).hexdigest()
    manifest = f"{digest}  {art_name}\n".encode("utf-8")
    signature = base64.b64encode(ed_sign(manifest, seed)) + b"\n"

    manifest_url = "https://example.invalid/SHA256SUMS"
    sig_url = "https://example.invalid/SHA256SUMS.sig"
    art_url = f"https://example.invalid/{art_name}"
    files = {manifest_url: manifest, sig_url: signature}
    info = {
        "latest": f"v{version}",
        "url": "https://example.invalid/releases",
        "notes": "新功能",
        "source": "gitee/release",
        "assets": [
            {"name": "SHA256SUMS", "url": manifest_url},
            {"name": "SHA256SUMS.sig", "url": sig_url},
            {"name": art_name, "url": art_url},
        ],
    }
    cfg = {"repo": "x/y", "public_key": public.hex(), "require_signature": True}
    return info, cfg, files, digest, art_name


def test_signed_release_verifies_and_exposes_hash(monkeypatch):
    info, cfg, files, digest, art_name = _sign_release_fixture()
    monkeypatch.setattr(upd, "_fetch_gitee", lambda repo, timeout: info)
    monkeypatch.setattr(upd, "_get_bytes", lambda url, timeout, max_bytes=256 * 1024: files.get(url))
    upd.reset_cache()
    data = upd.check(dict(cfg), force=True)
    assert data["ok"] is True and data["has_update"] is True
    assert data["verified"] is True and data["verification"] == "ok"
    assert data["sha256"] == digest and data["artifact"] == art_name
    assert data["url"].endswith(art_name)
    assert data["key_id"] and len(data["key_id"]) == 16


def test_tampered_manifest_refuses_update(monkeypatch):
    info, cfg, files, _digest, _name = _sign_release_fixture()
    # 篡改清单（换一个 sha256）但沿用旧签名 → 验签失败
    manifest_url = "https://example.invalid/SHA256SUMS"
    files[manifest_url] = files[manifest_url].replace(b"  Kwey", b"  evil")
    monkeypatch.setattr(upd, "_fetch_gitee", lambda repo, timeout: info)
    monkeypatch.setattr(upd, "_get_bytes", lambda url, timeout, max_bytes=256 * 1024: files.get(url))
    upd.reset_cache()
    data = upd.check(dict(cfg), force=True)
    assert data["ok"] is False and data["has_update"] is False
    assert data["verified"] is False and data["verification"] == "failed"
    assert "拒绝" in data["message"]


def test_wrong_key_refuses_update(monkeypatch):
    info, cfg, files, _digest, _name = _sign_release_fixture()
    cfg["public_key"] = "00" * 32     # 合法格式但不匹配
    monkeypatch.setattr(upd, "_fetch_gitee", lambda repo, timeout: info)
    monkeypatch.setattr(upd, "_get_bytes", lambda url, timeout, max_bytes=256 * 1024: files.get(url))
    upd.reset_cache()
    data = upd.check(dict(cfg), force=True)
    assert data["ok"] is False and data["has_update"] is False
    assert data["verification"] == "failed"


def test_missing_signature_assets_refuses_update(monkeypatch):
    info, cfg, _files, _digest, _name = _sign_release_fixture()
    info["assets"] = [a for a in info["assets"] if a["name"] == "Kwey-9.9.9-win64.zip"]
    monkeypatch.setattr(upd, "_fetch_gitee", lambda repo, timeout: info)
    upd.reset_cache()
    data = upd.check(dict(cfg), force=True)
    assert data["ok"] is False and data["has_update"] is False
    assert data["verification"] == "missing"
    assert "SHA256SUMS" in data["message"]


def test_manifest_without_matching_artifact_refuses_update(monkeypatch):
    info, cfg, files, _digest, _name = _sign_release_fixture(artifact="Kwey-9.9.9-linux-x64.tar.gz")
    info["assets"].append({"name": "Kwey-9.9.9-win64.7z", "url": "https://example.invalid/x.7z"})
    # 清单里的产物也被换成 assets 里存在的另一个名字才可能被选中；这里把清单里文件名删掉场景：
    # 直接改写签名为另一个合法清单：只列不存在于 assets 的文件 → missing
    info2 = dict(info)
    info2["assets"] = [a for a in info["assets"] if a["name"] in ("SHA256SUMS", "SHA256SUMS.sig")]
    monkeypatch.setattr(upd, "_fetch_gitee", lambda repo, timeout: info2)
    monkeypatch.setattr(upd, "_get_bytes", lambda url, timeout, max_bytes=256 * 1024: files.get(url))
    upd.reset_cache()
    data = upd.check(dict(cfg), force=True)
    assert data["ok"] is False and data["has_update"] is False
    assert data["verification"] == "missing"


def test_trusted_key_file_is_valid():
    from app.update_trust import TRUSTED_PUBLIC_KEYS
    from app.update_sign import key_from_hex

    assert TRUSTED_PUBLIC_KEYS, "app/update_trust.py 应内置发布公钥"
    for key in TRUSTED_PUBLIC_KEYS:
        assert len(key_from_hex(key)) == 32
