"""打开 vault 前的快速预检。

背景：把桌面/项目根等大目录误当知识库时，``Indexer.full_scan`` 会递归扫描全部文件
（含 release/build/node_modules 等），可能耗时数十秒甚至分钟级。预检用
``os.scandir`` 广度遍历，数到上限立即停止，用于：
- 盘根目录直接拒绝（打开毫无意义且危险）；
- 非已有 vault 且文件数超过阈值时，要求前端二次确认（force=true）才继续；
- 返回 has_kwey，供前端提示「该文件夹不是现有知识库，将新建索引」。

预检本身限制最大遍历量（默认 5000 个文件即停），不会重演全量扫描。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict

# 非已有 vault 的目录：文件数超过该值需要用户明确确认
DEFAULT_FILE_LIMIT = 5000
# 预检最多统计到的文件数（到上限即停，保证预检毫秒级）
_SCAN_LIMIT = DEFAULT_FILE_LIMIT + 1
# 与 indexer 的忽略目录保持一致：这些目录不会进入索引，无需计数
_SKIP_DIRS = {".kwey", ".trash", ".git"}


def inspect_candidate(root: Path, limit: int = _SCAN_LIMIT) -> Dict[str, object]:
    """快速统计候选目录（不跟随符号链接），返回打开前决策信息。"""
    root = Path(root).resolve()
    files = 0
    truncated = False
    stack = [root]
    while stack and not truncated:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in _SKIP_DIRS:
                                stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            files += 1
                            if files > limit:
                                truncated = True
                                break
                    except OSError:
                        continue
        except OSError:
            continue
    return {
        "path": str(root),
        "file_count": files,
        "truncated": truncated,
        "has_kwey": (root / ".kwey").is_dir(),
        "is_root": root.parent == root,
        "limit": DEFAULT_FILE_LIMIT,
    }