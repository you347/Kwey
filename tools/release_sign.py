"""发布包离线签名/验签工具（Ed25519 + SHA-256 清单）。

用法：
    python tools/release_sign.py keygen --out release-signing.key --pub-out app/update_trust.py
    python tools/release_sign.py pubkey --key release-signing.key
    python tools/release_sign.py sign --key release-signing.key --out-dir release \
        release/Kwey-0.5.5-linux-x64.tar.gz release/Kwey-0.5.5-win64.zip
    python tools/release_sign.py verify --pubkey <hex> \
        --manifest release/SHA256SUMS --sig release/SHA256SUMS.sig \
        [--file release/Kwey-0.5.5-win64.zip ...]

约定（更新器 app/update.py 读取同格式）：
- 清单文件 `SHA256SUMS`：每行 `<sha256 64 位 hex><两个空格><文件名>`，UTF-8、按文件名排序；
- 签名文件 `SHA256SUMS.sig`：对清单文件**原始字节**的 Ed25519 签名（64 字节）base64 单行文本；
- 私钥文件仅含 32 字节 seed 的 hex（64 字符），不得入库（见 .gitignore / docs/RELEASE-SIGNING.md）。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.update_sign import (  # noqa: E402
    key_from_hex,
    public_key_from_seed,
    seed_from_hex,
    sign as ed_sign,
    verify as ed_verify,
)

MANIFEST_NAME = "SHA256SUMS"
SIG_NAME = "SHA256SUMS.sig"
_HEX = set("0123456789abcdefABCDEF")


def _read_key(path: Path) -> bytes:
    raw = Path(path).read_text(encoding="utf-8").strip()
    # 兼容带注释/空行的私钥文件：取第一行有效 hex
    for line in raw.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return seed_from_hex(line)
    raise SystemExit(f"私钥文件为空: {path}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(files: list[Path]) -> bytes:
    """生成清单字节：按文件名排序，去重；拒绝不存在文件。"""
    entries: dict[str, str] = {}
    for path in files:
        p = Path(path)
        if not p.is_file():
            raise SystemExit(f"待签名文件不存在: {p}")
        entries[p.name] = _sha256_file(p)
    if not entries:
        raise SystemExit("没有待签名的文件")
    lines = [f"{entries[name]}  {name}\n" for name in sorted(entries)]
    return "".join(lines).encode("utf-8")


def parse_manifest(text: str) -> dict[str, str]:
    """解析 SHA256SUMS → {文件名: sha256hex}；格式非法抛 ValueError。"""
    out: dict[str, str] = {}
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise ValueError(f"清单第 {lineno} 行格式错误")
        digest, name = parts[0].strip(), parts[1].strip()
        if len(digest) != 64 or any(c not in _HEX for c in digest):
            raise ValueError(f"清单第 {lineno} 行 sha256 非法")
        name = name.lstrip("*").strip()
        if not name or "/" in name or "\\" in name:
            raise ValueError(f"清单第 {lineno} 行文件名非法")
        out[name] = digest.lower()
    if not out:
        raise ValueError("清单为空")
    return out


def _write_keypair(out: Path, pub_out: Path | None, force: bool) -> int:
    out = Path(out)
    if out.exists() and not force:
        raise SystemExit(f"私钥已存在（用 --force 覆盖）: {out}")
    seed = os.urandom(32)
    public = public_key_from_seed(seed)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(seed.hex() + "\n", encoding="utf-8")
    try:
        os.chmod(out, 0o600)
    except OSError:
        pass
    print(f"私钥: {out}（请离线备份，勿提交仓库）")
    print(f"公钥 hex: {public.hex()}")
    if pub_out:
        p = Path(pub_out)
        p.write_text(
            '"""更新验签信任根（由 tools/release_sign.py keygen 生成，可手工维护多把公钥）。\n\n'
            '只放公钥；私钥保存在离线/本机安全位置（release-signing.key，已 gitignore）。\n'
            '轮换密钥时把新公钥加入列表（旧公钥可保留以验证历史发布）。\n"""\n\n'
            "TRUSTED_PUBLIC_KEYS: tuple[str, ...] = (\n"
            f'    "{public.hex()}",\n'
            ")\n",
            encoding="utf-8",
        )
        print(f"已写入信任根: {p}")
    return 0


def cmd_keygen(args) -> int:
    return _write_keypair(Path(args.out), Path(args.pub_out) if args.pub_out else None, args.force)


def cmd_pubkey(args) -> int:
    seed = _read_key(Path(args.key))
    print(public_key_from_seed(seed).hex())
    return 0


def cmd_sign(args) -> int:
    seed = _read_key(Path(args.key))
    manifest = build_manifest([Path(f) for f in args.files])
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(args.manifest_out) if args.manifest_out else out_dir / MANIFEST_NAME
    sig_path = Path(args.sig_out) if args.sig_out else manifest_path.with_name(manifest_path.name + ".sig")
    signature = ed_sign(manifest, seed)
    manifest_path.write_bytes(manifest)
    sig_path.write_text(base64.b64encode(signature).decode("ascii") + "\n", encoding="utf-8")
    print(f"清单: {manifest_path}（{len(manifest.splitlines())} 个文件）")
    print(f"签名: {sig_path}")
    print(f"公钥 hex: {public_key_from_seed(seed).hex()}")
    for line in manifest.decode("utf-8").splitlines():
        print("  " + line)
    return 0


def cmd_verify(args) -> int:
    manifest_path = Path(args.manifest)
    sig_path = Path(args.sig)
    if not manifest_path.is_file() or not sig_path.is_file():
        raise SystemExit("清单或签名文件不存在")
    manifest = manifest_path.read_bytes()
    try:
        signature = base64.b64decode(sig_path.read_text(encoding="utf-8").strip(), validate=True)
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"签名不是合法 base64: {exc}") from exc
    keys = [k.strip() for k in (args.pubkey or "").split(",") if k.strip()]
    if not keys:
        raise SystemExit("缺少 --pubkey")
    matched = None
    for key_hex in keys:
        try:
            public = key_from_hex(key_hex)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
        if ed_verify(manifest, signature, public):
            matched = key_hex
            break
    if matched is None:
        raise SystemExit("验签失败：签名与清单不匹配任何公钥")
    print(f"验签通过（公钥 {matched[:16]}…）")
    entries = parse_manifest(manifest.decode("utf-8"))
    for f in args.file or []:
        path = Path(f)
        if not path.is_file():
            raise SystemExit(f"文件不存在: {path}")
        actual = _sha256_file(path)
        expected = entries.get(path.name)
        if expected is None:
            raise SystemExit(f"清单缺少文件: {path.name}")
        if actual != expected:
            raise SystemExit(f"哈希不匹配: {path.name}（实际 {actual}，清单 {expected}）")
        print(f"  OK {path.name} {actual[:16]}…")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Kwey 发布包签名/验签")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("keygen", help="生成 Ed25519 私钥并可选写入信任根")
    p.add_argument("--out", required=True, help="私钥输出路径（hex seed）")
    p.add_argument("--pub-out", default="", help="把公钥写入 app/update_trust.py")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_keygen)

    p = sub.add_parser("pubkey", help="由私钥打印公钥")
    p.add_argument("--key", required=True)
    p.set_defaults(func=cmd_pubkey)

    p = sub.add_parser("sign", help="生成 SHA256SUMS 与 Ed25519 签名")
    p.add_argument("--key", required=True)
    p.add_argument("--out-dir", default=str(ROOT / "release"))
    p.add_argument("--manifest-out", default="")
    p.add_argument("--sig-out", default="")
    p.add_argument("files", nargs="+")
    p.set_defaults(func=cmd_sign)

    p = sub.add_parser("verify", help="校验清单签名与文件哈希")
    p.add_argument("--pubkey", required=True, help="公钥 hex（多个用逗号分隔）")
    p.add_argument("--manifest", required=True)
    p.add_argument("--sig", required=True)
    p.add_argument("--file", action="append", default=[])
    p.set_defaults(func=cmd_verify)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
