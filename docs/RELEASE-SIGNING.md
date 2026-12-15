# 发布签名与更新验签（批次 B）

更新器只做「告知」，不静默下载替换；从本批次起，**只提示验签通过的发布包**。

## 信任模型

- 算法：Ed25519（RFC 8032，纯 Python 实现 `app/update_sign.py`，经 RFC 向量与 Node 交叉验证）+ SHA-256。
- 清单：`SHA256SUMS`，每行 `<sha256 64hex><两个空格><文件名>`，UTF-8、按文件名排序。
- 签名：`SHA256SUMS.sig`，对清单**原始字节**的 Ed25519 签名（64 字节）base64 单行文本。
- 信任根：`app/update_trust.py` 的 `TRUSTED_PUBLIC_KEYS`（只放公钥，可多把用于轮换）。配置 `update.public_key` 与环境 `KWEY_UPDATE_PUBKEY` 可追加公钥（测试/自签用）。
- 私钥：32 字节 seed 的 hex（64 字符），默认路径仓库根 `release-signing.key`（已 gitignore），**绝不提交**；离线备份。

## 密钥生成与轮换

```bash
python tools/release_sign.py keygen --out release-signing.key --pub-out app/update_trust.py
python tools/release_sign.py pubkey --key release-signing.key
```

- 轮换：生成新私钥 → 把新公钥追加到 `TRUSTED_PUBLIC_KEYS`（旧公钥保留以验证历史发布）→ 用新私钥签后续发布。
- 当前仓库内置了一把项目公钥（`a125e751cae4fc31…`），对应私钥由维护者离线保存；若私钥丢失请重新 keygen 并更新信任根。

## 发布步骤（检查单）

1. `python -m pip install -r requirements.txt pyinstaller`
2. Windows：`python build.py --installer --sign-key release-signing.key`；Linux/macOS：`python build.py --sign-key release-signing.key`
   - 产生产物：`release/Kwey-<ver>-<platform>.(zip|tar.gz)`、Windows 另有 `Kwey-<ver>-win64-setup.exe`、以及 `release/SHA256SUMS`、`release/SHA256SUMS.sig`。
3. 手工验签：`python tools/release_sign.py verify --pubkey <公钥hex> --manifest release/SHA256SUMS --sig release/SHA256SUMS.sig --file release/<产物>`。
4. 发布到 Gitee / GitHub Release：**产物与 `SHA256SUMS`、`SHA256SUMS.sig` 必须一起上传**（assets 名称保持原样）。
5. 用旧版本客户端的「设置 → 关于 → 检查更新」确认：显示已验签与 SHA-256 前缀；篡改清单/缺签名时必须显示拒绝且不出现下载链接。

CI 中：在仓库 Secrets 配置 `KWEY_SIGN_KEY`（私钥 hex），`workflow_dispatch` 或 `v*` tag 触发的 `build` job 会自动签名并上传 artifacts。

## 更新器行为（`app/update.py`）

1. 读取 Release assets，查找 `SHA256SUMS` 与 `SHA256SUMS.sig`（不下载安装包本体）。
2. 用信任公钥逐一验证签名；解析清单，按产物后缀优先级（`.exe` > `.zip` > `.tar.gz` > `.tar.xz` > `.dmg` > `.appimage`）选出清单中存在的发布包。
3. 成功：返回 `verified=true, verification="ok", artifact, sha256, url=产物下载地址`；缓存 6 小时。
4. 失败：返回 `ok=false, has_update=false, verified=false, verification="missing"|"failed", message`，**不返回下载链接、不缓存**（下次可重试）。
5. 兼容开关：`update.require_signature=false` 仅用于旧发布/测试，生产保持默认 `true`。

## 限制与后续

- 更新器仍只展示链接、不自动下载/校验安装包本体；未来若做自动下载，必须在落盘前用清单里的 sha256 再校验一次。
- Windows 安装包代码签名证书（Authenticode）尚未配置；Ed25519 清单解决「发布内容可信」，Authenticode 解决「发布者身份/系统信任」，二者互补，有付费用户后补。
