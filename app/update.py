"""版本检查（自动更新第一半：告知；第二半是安装器覆盖安装）。

刻意不做「静默下载替换 exe」：本地优先产品的更新应当由用户决定，
且 Windows 上替换运行中的 exe 需要额外的 helper 进程，收益不抵风险。

数据源：
- Gitee Releases：``/api/v5/repos/{owner}/{repo}/releases/latest``（国内快，主用）
- 没有 Release 时回落到 tags（`v0.2.0` 也能比较）
- GitHub 作为可选（海外用户）

**验签（批次 B）**：发现新版本后必须读取 Release 里的 ``SHA256SUMS`` 与
``SHA256SUMS.sig``（对清单原始字节的 Ed25519 签名，base64），用
``app/update_trust.py`` 的内置公钥验签并取出目标产物 sha256；任一缺失/不匹配
都返回 ``ok=false, has_update=false, verification=missing|failed``，绝不展示下载链接。
（``update.require_signature=false`` 仅用于旧发布/测试显式关闭。）

失败一律静默降级为 ``ok=false``，绝不因为检查更新拖慢启动或弹错误。
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from app.update_sign import key_from_hex, verify as ed25519_verify

logger = logging.getLogger("kwey.update")

DEFAULTS: Dict[str, Any] = {
    "platform": "gitee",          # gitee | github
    "repo": "ye-jun-hao55/kwey",
    "timeout": 6.0,
    "cache_seconds": 6 * 3600,
    "require_signature": True,
    "public_key": "",             # 可选：额外信任的公钥 hex（逗号分隔/列表），测试与自签发布用
}

MANIFEST_NAME = "SHA256SUMS"
SIGNATURE_NAME = "SHA256SUMS.sig"
_MANIFEST_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")
_ARTIFACT_PRIORITY = (".exe", ".zip", ".tar.gz", ".tar.xz", ".dmg", ".appimage")

_SEMVER_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(?:[-+]([\w.]+))?", re.IGNORECASE)
_CACHE: Dict[str, Any] = {"at": 0.0, "data": None}
_UA = "Kwey-Updater/1.0"


def current_version() -> str:
    from app import __version__

    return str(__version__)


def parse_version(text: str) -> Tuple[int, int, int]:
    match = _SEMVER_RE.search(str(text or ""))
    if not match:
        return (0, 0, 0)
    return tuple(int(part) for part in match.groups()[:3])  # type: ignore[return-value]


def is_newer(latest: str, current: str) -> bool:
    return parse_version(latest) > parse_version(current)


def _get_json(url: str, timeout: float) -> Optional[Any]:
    request = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError) as exc:
        logger.info("检查更新失败 %s: %s", url, exc)
        return None


def _get_bytes(url: str, timeout: float, max_bytes: int = 256 * 1024) -> Optional[bytes]:
    """下载签名清单/签名等小文件；超限或失败返回 None（绝不下载安装包本体）。"""
    request = urllib.request.Request(url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(max_bytes + 1)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ValueError) as exc:
        logger.info("下载更新签名材料失败 %s: %s", url, exc)
        return None
    if len(data) > max_bytes:
        return None
    return data


def _asset_list(raw: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or item.get("url") or "").strip()
        if name and url:
            out.append({"name": name, "url": url})
    return out


def _fetch_gitee(repo: str, timeout: float) -> Optional[Dict[str, Any]]:
    base = f"https://gitee.com/api/v5/repos/{repo}"
    release = _get_json(f"{base}/releases/latest", timeout)
    if isinstance(release, dict) and release.get("tag_name"):
        assets = _asset_list(release.get("assets") or [])
        url = ""
        for asset in assets:
            if asset["name"].endswith(".exe"):
                url = asset["url"]
                break
        return {
            "latest": str(release.get("tag_name")),
            "url": url or release.get("html_url") or f"https://gitee.com/{repo}/releases",
            "notes": str(release.get("body") or "")[:4000],
            "published_at": release.get("created_at") or release.get("released_at"),
            "source": "gitee/release",
            "assets": assets,
        }
    tags = _get_json(f"{base}/tags", timeout)
    if isinstance(tags, list) and tags:
        names = [str(t.get("name")) for t in tags if isinstance(t, dict) and t.get("name")]
        names.sort(key=parse_version, reverse=True)
        if names:
            return {
                "latest": names[0],
                "url": f"https://gitee.com/{repo}/releases",
                "notes": "仓库还没有 Release，按最新 tag 比较；安装包请到 Release 页下载。",
                "published_at": None,
                "source": "gitee/tags",
            }
    return None


def _fetch_github(repo: str, timeout: float) -> Optional[Dict[str, Any]]:
    data = _get_json(f"https://api.github.com/repos/{repo}/releases/latest", timeout)
    if isinstance(data, dict) and data.get("tag_name"):
        assets = _asset_list(data.get("assets") or [])
        url = ""
        for asset in assets:
            if asset["name"].endswith(".exe"):
                url = asset["url"]
                break
        return {
            "latest": str(data.get("tag_name")),
            "url": url or data.get("html_url") or f"https://github.com/{repo}/releases",
            "notes": str(data.get("body") or "")[:4000],
            "published_at": data.get("published_at"),
            "source": "github/release",
            "assets": assets,
        }
    return None


def _trusted_keys(cfg: Dict[str, Any]) -> List[str]:
    """信任公钥集合：配置公钥 + 环境变量 + 内置信任根（app/update_trust.py）。"""
    raw: List[Any] = []
    if cfg.get("public_key"):
        val = cfg["public_key"]
        raw += val if isinstance(val, (list, tuple)) else str(val).split(",")
    env = os.environ.get("KWEY_UPDATE_PUBKEY", "")
    if env:
        raw += env.split(",")
    try:
        from app.update_trust import TRUSTED_PUBLIC_KEYS

        raw += list(TRUSTED_PUBLIC_KEYS or ())
    except Exception:  # noqa: BLE001 —— 信任根缺失按未配置处理
        pass
    keys: List[str] = []
    for item in raw:
        text = str(item or "").strip().lower()
        if text and text not in keys:
            keys.append(text)
    return keys


def _parse_manifest(text: str) -> Dict[str, str]:
    entries: Dict[str, str] = {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = _MANIFEST_LINE_RE.match(line)
        if not match:
            raise ValueError(f"清单第 {lineno} 行格式错误")
        digest, name = match.group(1).lower(), match.group(2).strip()
        if not name or "/" in name or "\\" in name:
            raise ValueError(f"清单第 {lineno} 行文件名非法")
        entries[name] = digest
    if not entries:
        raise ValueError("清单为空")
    return entries


def _pick_artifact(assets: List[Dict[str, str]], entries: Dict[str, str]) -> Optional[Dict[str, str]]:
    candidates = [a for a in assets if a["name"] in entries]
    if not candidates:
        return None

    def rank(asset: Dict[str, str]) -> int:
        lower = asset["name"].lower()
        for idx, suffix in enumerate(_ARTIFACT_PRIORITY):
            if lower.endswith(suffix):
                return idx
        return len(_ARTIFACT_PRIORITY)

    return sorted(candidates, key=rank)[0]


def verify_release(info: Dict[str, Any], cfg: Dict[str, Any], *, timeout: float = 6.0) -> Tuple[bool, str, Dict[str, Any]]:
    """校验 Release 的 SHA256SUMS + Ed25519 签名，返回 (ok, status, detail)。

    status: ok / missing（缺清单、签名、公钥或产物）/ failed（验签/格式/哈希条目非法）。
    detail 包含 message；ok 时包含 artifact / sha256 / artifact_url / key_id / verified。
    """
    assets = [a for a in (info.get("assets") or []) if isinstance(a, dict) and a.get("name") and a.get("url")]
    by_name = {str(a["name"]): str(a["url"]) for a in assets}
    manifest_url = by_name.get(MANIFEST_NAME)
    sig_url = by_name.get(SIGNATURE_NAME)
    if not manifest_url or not sig_url:
        return False, "missing", {
            "message": "发布缺少 SHA256SUMS / SHA256SUMS.sig，未验签（已拒绝提示下载）"
        }
    manifest_bytes = _get_bytes(manifest_url, timeout)
    sig_bytes = _get_bytes(sig_url, timeout)
    if manifest_bytes is None or sig_bytes is None:
        return False, "missing", {"message": "更新签名清单下载失败（已拒绝提示下载）"}
    try:
        signature = base64.b64decode(sig_bytes.strip(), validate=True)
    except Exception:  # noqa: BLE001
        return False, "failed", {"message": "签名文件不是合法 base64（已拒绝提示下载）"}
    keys = _trusted_keys(cfg)
    if not keys:
        return False, "missing", {"message": "未配置更新验签公钥（app/update_trust.py），已拒绝提示下载"}
    matched_key = ""
    for key_text in keys:
        try:
            public = key_from_hex(key_text)
        except ValueError:
            continue
        if ed25519_verify(manifest_bytes, signature, public):
            matched_key = key_text
            break
    if not matched_key:
        return False, "failed", {"message": "更新包签名校验失败，已拒绝提示下载"}
    try:
        manifest_text = manifest_bytes.decode("utf-8")
        entries = _parse_manifest(manifest_text)
    except (UnicodeDecodeError, ValueError) as exc:
        return False, "failed", {"message": f"签名清单格式非法（{exc}），已拒绝提示下载"}
    chosen = _pick_artifact(assets, entries)
    if chosen is None:
        return False, "missing", {"message": "签名清单里没有可下载的发布包，已拒绝提示下载"}
    digest = entries[chosen["name"]]
    return True, "ok", {
        "message": "",
        "verified": True,
        "verification": "ok",
        "artifact": chosen["name"],
        "sha256": digest,
        "artifact_url": chosen["url"],
        "key_id": matched_key[:16],
    }


def check(config: Optional[Dict[str, Any]] = None, *, force: bool = False) -> Dict[str, Any]:
    """检查更新。结果缓存 6 小时；网络失败不抛错。"""
    cfg = dict(DEFAULTS)
    for key, value in (config or {}).items():
        if value is not None:
            cfg[key] = value
    repo = str(cfg.get("repo") or DEFAULTS["repo"])
    platform = str(cfg.get("platform") or "gitee").lower()
    timeout = float(cfg.get("timeout") or DEFAULTS["timeout"])
    version = current_version()

    now = time.time()
    if not force and _CACHE["data"] and now - _CACHE["at"] < float(cfg["cache_seconds"]):
        cached = dict(_CACHE["data"])
        cached["cached"] = True
        return cached

    info = _fetch_gitee(repo, timeout) if platform != "github" else _fetch_github(repo, timeout)
    if info is None and platform != "github":
        info = _fetch_github(repo, timeout)     # Gitee 挂了再试 GitHub

    if info is None:
        result = {
            "ok": False, "current": version, "latest": None, "has_update": False,
            "url": f"https://gitee.com/{repo}/releases" if platform != "github" else f"https://github.com/{repo}/releases",
            "message": "检查更新失败（网络不可达或仓库无 Release）",
        }
        return result

    result = {
        "ok": True,
        "current": version,
        "latest": info["latest"],
        "latest_version": ".".join(str(p) for p in parse_version(info["latest"])),
        "has_update": is_newer(info["latest"], version),
        "url": info.get("url"),
        "notes": info.get("notes") or "",
        "published_at": info.get("published_at"),
        "source": info.get("source"),
        "message": "",
        "verified": False,
        "verification": "not_needed",
    }
    if result["has_update"]:
        if bool(cfg.get("require_signature", True)):
            ok_sig, status, detail = verify_release(info, cfg, timeout=timeout)
            if not ok_sig:
                # 绝不展示下载：ok=false + has_update=false + verification 说明原因
                result.update({
                    "ok": False,
                    "has_update": False,
                    "verified": False,
                    "verification": status,
                    "message": detail.get("message") or "更新包验签失败",
                })
                return result
            result.update(detail)
            if detail.get("artifact_url"):
                result["url"] = detail["artifact_url"]
        else:
            result.update({"verified": False, "verification": "disabled"})
    _CACHE["at"], _CACHE["data"] = now, result
    return result


def reset_cache() -> None:
    _CACHE["at"], _CACHE["data"] = 0.0, None
