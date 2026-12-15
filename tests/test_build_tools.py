"""打包工具：跨平台标签/归档、发布签名清单与更新器验签闭环。"""

from __future__ import annotations

import base64
import hashlib
import tarfile
from pathlib import Path

import build
from app import update as upd
from app.update_sign import public_key_from_seed, seed_from_hex
from tools import release_sign


def test_platform_tags_and_archive_names():
    assert build.platform_tag("win32", "AMD64") == "win64"
    assert build.platform_tag("linux", "x86_64") == "linux-x64"
    assert build.platform_tag("linux", "aarch64") == "linux-arm64"
    assert build.platform_tag("darwin", "arm64") == "macos-arm64"
    assert build.bundle_exe_name("win32") == "Kwey.exe"
    assert build.bundle_exe_name("linux") == "Kwey"
    assert build.release_archive_name("0.5.5", "win32", "AMD64") == "Kwey-0.5.5-win64.zip"
    assert build.release_archive_name("0.5.5", "linux", "x86_64") == "Kwey-0.5.5-linux-x64.tar.gz"
    assert build.release_archive_name("0.5.5", "darwin", "arm64") == "Kwey-0.5.5-macos-arm64.tar.gz"


def test_make_tar_keeps_layout_and_exec_bit(tmp_path: Path):
    folder = tmp_path / "Kwey"
    internal = folder / "_internal"
    internal.mkdir(parents=True)
    exe = folder / "Kwey"
    exe.write_bytes(b"#!/bin/sh\necho kwey\n")
    exe.chmod(0o755)
    (internal / "data.bin").write_bytes(b"x" * 100)

    target = tmp_path / "Kwey-0.5.5-linux-x64.tar.gz"
    build.make_archive(folder, target)
    assert target.is_file() and target.stat().st_size > 0
    with tarfile.open(target, "r:gz") as tf:
        names = set(tf.getnames())
        assert "Kwey/Kwey" in names and "Kwey/_internal/data.bin" in names
        member = tf.getmember("Kwey/Kwey")
        assert member.mode & 0o111, "可执行位应保留"


def test_sign_release_feeds_update_verification(tmp_path: Path, monkeypatch):
    key = tmp_path / "release.key"
    key.write_text("11" * 32 + "\n", encoding="utf-8")
    artifact = tmp_path / "Kwey-1.2.3-linux-x64.tar.gz"
    artifact.write_bytes(b"artifact-bytes-1.2.3")
    out_dir = tmp_path / "release"
    assert build.sign_release([artifact], key, out_dir=out_dir) == 0

    manifest = out_dir / "SHA256SUMS"
    sig = out_dir / "SHA256SUMS.sig"
    assert manifest.is_file() and sig.is_file()
    signature = base64.b64decode(sig.read_text().strip())
    assert len(signature) == 64
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    assert manifest.read_text(encoding="utf-8") == f"{digest}  {artifact.name}\n"

    entries = release_sign.parse_manifest(manifest.read_text(encoding="utf-8"))
    assert entries[artifact.name] == digest

    # 更新器读取同一套清单/签名：验签通过并取到产物哈希
    pub_hex = public_key_from_seed(seed_from_hex(key.read_text())).hex()
    files = {
        "https://example.invalid/SHA256SUMS": manifest.read_bytes(),
        "https://example.invalid/SHA256SUMS.sig": sig.read_bytes(),
    }
    info = {
        "latest": "v1.2.3",
        "url": "https://example.invalid/releases",
        "source": "github/release",
        "assets": [
            {"name": "SHA256SUMS", "url": "https://example.invalid/SHA256SUMS"},
            {"name": "SHA256SUMS.sig", "url": "https://example.invalid/SHA256SUMS.sig"},
            {"name": artifact.name, "url": f"https://example.invalid/{artifact.name}"},
        ],
    }
    monkeypatch.setattr(upd, "_get_bytes", lambda url, timeout, max_bytes=256 * 1024: files.get(url))
    ok, status, detail = upd.verify_release(
        info, {"public_key": pub_hex, "require_signature": True}, timeout=2.0
    )
    assert ok is True and status == "ok"
    assert detail["artifact"] == artifact.name and detail["sha256"] == digest
    assert detail["artifact_url"].endswith(artifact.name)

    # 篡改清单（换哈希但沿用旧签名）→ 验签必须失败
    files["https://example.invalid/SHA256SUMS"] = manifest.read_bytes().replace(
        digest.encode(), ("0" * 64).encode()
    )
    ok2, status2, _detail2 = upd.verify_release(
        info, {"public_key": pub_hex, "require_signature": True}, timeout=2.0
    )
    assert ok2 is False and status2 == "failed"
