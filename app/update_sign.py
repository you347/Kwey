"""Ed25519 纯 Python 实现（RFC 8032）：发布包离线签名与更新验签。

只依赖 hashlib（SHA-512）与大整数运算，不引入 cryptography / PyNaCl 运行时依赖，
Windows / macOS / Linux 源码与冻结包行为一致。私钥为 32 字节 seed（hex 存储），
公钥 32 字节，签名为 64 字节（R || S）。实现经 RFC 8032 TEST 1/2/3 与 Node
crypto Ed25519 交叉验证（见 tests/test_update_sign.py）。
"""

from __future__ import annotations

import hashlib

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
I = pow(2, (P - 1) // 4, P)

Point = tuple  # (X, Y, Z, T) extended coordinates


def _inv(x: int) -> int:
    return pow(x, P - 2, P)


def _recover_x(y: int, sign: int):
    """由 y 与符号位恢复 x（RFC 8032 §5.1.3）；无解返回 None。"""
    if y >= P:
        return None
    x2 = (y * y - 1) * _inv(D * y * y + 1) % P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (P + 3) // 8, P)
    if x * x % P != x2:
        x = x * I % P
    if x * x % P != x2:
        return None
    if (x & 1) != sign:
        x = P - x
    return x


def _point_add(a: Point, b: Point) -> Point:
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    aa = (y1 - x1) * (y2 - x2) % P
    bb = (y1 + x1) * (y2 + x2) % P
    cc = t1 * 2 * D % P * t2 % P
    dd = z1 * 2 * z2 % P
    e = (bb - aa) % P
    f = (dd - cc) % P
    g = (dd + cc) % P
    h = (bb + aa) % P
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _point_mul(s: int, point: Point) -> Point:
    result = (0, 1, 1, 0)
    addend = point
    while s > 0:
        if s & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        s >>= 1
    return result


def _point_encode(point: Point) -> bytes:
    x, y, z, _t = point
    zi = _inv(z)
    x = x * zi % P
    y = y * zi % P
    encoded = y | ((x & 1) << 255)
    return encoded.to_bytes(32, "little")


def _point_decode(data: bytes):
    if len(data) != 32:
        return None
    value = int.from_bytes(data, "little")
    sign = value >> 255
    y = value & ((1 << 255) - 1)
    if y >= P:
        return None
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % P)


def _point_equal(a: Point, b: Point) -> bool:
    x1, y1, z1, _ = a
    x2, y2, z2, _ = b
    return (x1 * z2 - x2 * z1) % P == 0 and (y1 * z2 - y2 * z1) % P == 0


def _base_point() -> Point:
    y = 4 * _inv(5) % P
    x = _recover_x(y, 0)
    assert x is not None
    return (x, y, 1, x * y % P)


BASE = _base_point()


def _clamp_scalar(digest: bytes) -> int:
    head = bytearray(digest[:32])
    head[0] &= 248
    head[31] &= 63
    head[31] |= 64
    return int.from_bytes(head, "little")


def public_key_from_seed(seed: bytes) -> bytes:
    """32 字节 seed → 32 字节公钥。"""
    if len(seed) != 32:
        raise ValueError("Ed25519 seed 必须是 32 字节")
    a = _clamp_scalar(hashlib.sha512(seed).digest())
    return _point_encode(_point_mul(a, BASE))


def sign(message: bytes, seed: bytes) -> bytes:
    """确定性 Ed25519 签名（RFC 8032）→ 64 字节。"""
    if len(seed) != 32:
        raise ValueError("Ed25519 seed 必须是 32 字节")
    digest = hashlib.sha512(seed).digest()
    a = _clamp_scalar(digest)
    prefix = digest[32:]
    public = _point_encode(_point_mul(a, BASE))
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % L
    r_enc = _point_encode(_point_mul(r, BASE))
    k = int.from_bytes(
        hashlib.sha512(r_enc + public + message).digest(), "little"
    ) % L
    s = (r + k * a) % L
    return r_enc + s.to_bytes(32, "little")


def verify(message: bytes, signature: bytes, public_key: bytes) -> bool:
    """校验 Ed25519 签名；任何编码/长度/方程不符都返回 False，不抛错。"""
    try:
        if len(signature) != 64 or len(public_key) != 32:
            return False
        r_enc = signature[:32]
        s = int.from_bytes(signature[32:], "little")
        if s >= L:
            return False
        a_point = _point_decode(public_key)
        r_point = _point_decode(r_enc)
        if a_point is None or r_point is None:
            return False
        k = int.from_bytes(
            hashlib.sha512(r_enc + public_key + message).digest(), "little"
        ) % L
        lhs = _point_mul(s, BASE)
        rhs = _point_add(r_point, _point_mul(k, a_point))
        return _point_equal(lhs, rhs)
    except Exception:  # noqa: BLE001 —— 验签失败一律拒绝
        return False


def seed_from_hex(text: str) -> bytes:
    raw = bytes.fromhex(str(text or "").strip())
    if len(raw) != 32:
        raise ValueError("私钥 seed 需要 64 位 hex（32 字节）")
    return raw


def key_from_hex(text: str) -> bytes:
    raw = bytes.fromhex(str(text or "").strip())
    if len(raw) != 32:
        raise ValueError("公钥需要 64 位 hex（32 字节）")
    return raw
