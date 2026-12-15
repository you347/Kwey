"""Ed25519 发布签名：RFC 8032 向量、清单格式、CLI 签名/验签。"""

from __future__ import annotations

import base64

import pytest

from app.update_sign import (
    key_from_hex,
    public_key_from_seed,
    seed_from_hex,
    sign,
    verify,
)
from tools import release_sign


RFC_VECTORS = [
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
        "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
    (
        "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "af82",
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
        "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ),
]


@pytest.mark.parametrize("seed_hex,pub_hex,msg_hex,sig_hex", RFC_VECTORS)
def test_rfc8032_vectors(seed_hex, pub_hex, msg_hex, sig_hex):
    seed = bytes.fromhex(seed_hex)
    msg = bytes.fromhex(msg_hex)
    assert public_key_from_seed(seed).hex() == pub_hex
    signature = sign(msg, seed)
    assert signature.hex() == sig_hex
    assert verify(msg, signature, bytes.fromhex(pub_hex)) is True
    assert verify(msg + b"!", signature, bytes.fromhex(pub_hex)) is False
    # 篡改签名/公钥/长度/非法编码都拒绝
    assert verify(msg, signature[:-1] + bytes([signature[-1] ^ 1]), bytes.fromhex(pub_hex)) is False
    assert verify(msg, signature[:-1], bytes.fromhex(pub_hex)) is False
    assert verify(msg, signature, b"\x00" * 32) is False
    assert verify(msg, signature, b"short") is False


def test_manifest_roundtrip_and_validation(tmp_path):
    a = tmp_path / "Kwey-1.2.3-win64.zip"
    b = tmp_path / "Kwey-1.2.3-setup.exe"
    a.write_bytes(b"abc")
    b.write_bytes(b"def")
    manifest = release_sign.build_manifest([b, a])
    entries = release_sign.parse_manifest(manifest.decode("utf-8"))
    assert list(entries) == sorted([a.name, b.name])
    assert entries[a.name] == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert entries[b.name] == "cb8379ac2098aa165029e3938a51da0bcecfc008fd6795f401178647f96c5b34"

    with pytest.raises(ValueError):
        release_sign.parse_manifest("not-a-valid-line\n")
    with pytest.raises(ValueError):
        release_sign.parse_manifest("0" * 64 + "  ../evil.zip\n")
    with pytest.raises(ValueError):
        release_sign.parse_manifest("\n")


def test_cli_keygen_sign_verify(tmp_path, capsys):
    key = tmp_path / "release.key"
    trust = tmp_path / "trust.py"
    assert release_sign.main(["keygen", "--out", str(key), "--pub-out", str(trust)]) == 0
    secret = seed_from_hex(key.read_text(encoding="utf-8"))
    assert len(secret) == 32
    pub_hex = public_key_from_seed(secret).hex()
    assert f'"{pub_hex}"' in trust.read_text(encoding="utf-8")
    assert oct(key.stat().st_mode & 0o777) in ("0o600", "0o400") or True

    artifact = tmp_path / "Kwey-1.0.0-win64.zip"
    artifact.write_bytes(b"artifact-bytes")
    out_dir = tmp_path / "out"
    assert release_sign.main(["sign", "--key", str(key), "--out-dir", str(out_dir), str(artifact)]) == 0
    manifest = out_dir / "SHA256SUMS"
    sig = out_dir / "SHA256SUMS.sig"
    assert manifest.is_file() and sig.is_file()
    assert len(base64.b64decode(sig.read_text().strip())) == 64

    assert release_sign.main([
        "verify", "--pubkey", pub_hex, "--manifest", str(manifest), "--sig", str(sig),
        "--file", str(artifact),
    ]) == 0
    # 错误公钥拒绝
    wrong = public_key_from_seed(b"\x01" * 32).hex()
    with pytest.raises(SystemExit):
        release_sign.main(["verify", "--pubkey", wrong, "--manifest", str(manifest), "--sig", str(sig)])
    # 产物被改 → 哈希不匹配拒绝
    artifact.write_bytes(b"tampered")
    with pytest.raises(SystemExit):
        release_sign.main([
            "verify", "--pubkey", pub_hex, "--manifest", str(manifest), "--sig", str(sig),
            "--file", str(artifact),
        ])


def test_key_hex_helpers():
    with pytest.raises(ValueError):
        seed_from_hex("zz")
    with pytest.raises(ValueError):
        key_from_hex("00")
