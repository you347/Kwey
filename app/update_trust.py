"""更新验签信任根（由 tools/release_sign.py keygen 生成，可手工维护多把公钥）。

只放公钥；私钥保存在离线/本机安全位置（release-signing.key，已 gitignore）。
轮换密钥时把新公钥加入列表（旧公钥可保留以验证历史发布）。
"""

TRUSTED_PUBLIC_KEYS: tuple[str, ...] = (
    "a125e751cae4fc31381b8e112e50adb1097a01bb0cba2e66f07298f7fe2e91af",
)
