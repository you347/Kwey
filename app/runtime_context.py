"""Phase 3：vault 服务族的不可变运行时上下文。

此前 ``deps.py`` 用十几个模块级全局变量分两批赋值，切库或并发请求时存在
「核心实例已换、值班实例还是旧的」这类中间态。这里把整组实例打包成一个
frozen dataclass，由 deps 一次原子替换；对外仍保留模块级变量作为兼容层
（由 ``install_context`` 同步写回），因此现有调用方无需改动。

``RUNTIME`` 是一个轻量代理，挂到 ``app.state.runtime`` 后，属性访问永远落到
**当前**上下文，不会缓存旧实例。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional


@dataclass(frozen=True)
class VaultRuntimeContext:
    """一次 init_services 产出的整组实例；generation 每次切库自增。"""

    root: Optional[Path] = None
    service: Any = None
    config: Any = None
    eventbus: Any = None
    db: Any = None
    indexer: Any = None
    linkgraph: Any = None
    watcher: Any = None
    rewriter: Any = None
    snapshots: Any = None
    duty_store: Any = None
    duty_reader: Any = None
    duty_runtime: Any = None
    duty_supervisor: Any = None
    generation: int = 0

    def with_changes(self, **changes) -> "VaultRuntimeContext":
        """返回应用了局部更新的新实例（原实例不变）。"""
        return replace(self, **changes)

    @property
    def ready(self) -> bool:
        return self.service is not None


class RuntimeProxy:
    """``app.state.runtime`` 代理：不持有实例引用，避免旧实例残留。"""

    def __getattr__(self, name: str) -> Any:
        from app.api import deps  # 延迟导入，避开 deps ↔ runtime_context 的加载环

        return getattr(deps.get_context(), name)

    def __call__(self) -> VaultRuntimeContext:
        from app.api import deps

        return deps.get_context()


RUNTIME = RuntimeProxy()
