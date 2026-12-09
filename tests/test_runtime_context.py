"""Phase 3：VaultRuntimeContext 原子切换、兼容层一致性与 app.state.runtime 代理。"""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from app.api import deps
from app.runtime_context import VaultRuntimeContext
from app.server import create_app

_FIELDS = (
    "service", "config", "eventbus", "db", "indexer", "linkgraph", "watcher",
    "rewriter", "snapshots", "duty_store", "duty_reader", "duty_runtime",
    "duty_supervisor",
)


def test_context_matches_compat_globals(services, vault_dir):
    ctx = deps.get_context()
    assert ctx.ready
    assert ctx.root == vault_dir.resolve()
    assert ctx.generation >= 1
    assert ctx.service is deps.vault_service
    assert ctx.config is deps.vault_config
    assert ctx.db is deps.vault_db
    assert ctx.eventbus is deps.vault_eventbus
    assert ctx.indexer is deps.vault_indexer
    assert ctx.linkgraph is deps.vault_linkgraph
    assert ctx.watcher is deps.vault_watcher
    assert ctx.rewriter is deps.vault_rewriter
    assert ctx.snapshots is deps.vault_snapshots
    assert ctx.duty_store is deps.vault_duty_store


def test_reset_clears_everything_at_once(services):
    assert deps.get_context().ready
    deps.reset_services()
    ctx = deps.get_context()
    assert not ctx.ready
    assert all(getattr(ctx, name) is None for name in _FIELDS)
    assert deps.vault_service is None
    assert deps.vault_duty_supervisor is None


def test_generation_increments_on_reinit(services, vault_dir):
    before = deps.get_context().generation
    deps.init_services(vault_dir, open_now=False)
    assert deps.get_context().generation == before + 1


def test_runtime_proxy_never_caches_old_instance(services, vault_dir):
    app = create_app()
    assert app.state.runtime.service is deps.get_context().service
    deps.init_services(vault_dir, open_now=False)
    assert app.state.runtime.service is deps.get_context().service
    assert app.state.runtime().ready


def test_context_is_frozen_and_replaceable():
    ctx = VaultRuntimeContext(generation=1)
    changed = ctx.with_changes(generation=2)
    assert ctx.generation == 1 and changed.generation == 2
    with pytest.raises(FrozenInstanceError):
        ctx.generation = 9  # type: ignore[misc]
