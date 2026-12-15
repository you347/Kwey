"""混合检索（mode=hybrid）下 path:/tag:/file: 过滤与纯全文检索（mode=fts）一致。

思路：给索引挂一个「返回全部已索引笔记」的内存向量后端。对 FTS 命中为空的检索词，
hybrid 的结果完全来自向量候选，于是候选是否通过过滤直接决定结果集；
把它与「同一过滤条件 + 纯操作符查询」的 FTS 结果集比对。
"""

from __future__ import annotations

import pytest

from app.api import deps
from app.index.vector import VectorIndex

NOTES = {
    "notes/读书/甲.md": ["读书/2026", "Project/Alpha"],
    "notes/读书/乙.md": ["读书/2026"],
    "notes/工作/丙.md": ["Project/Alpha"],
    "Journal/daily.md": ["读书/2026"],
    "a_b/c.md": [],
    "axb/c.md": [],
    "a%b/d.md": [],
}


class _AllNotesBackend(VectorIndex):
    """query 永远返回全部已登记笔记：让 hybrid 的结果只取决于过滤函数。"""

    name = "test-all-notes"

    def __init__(self, paths) -> None:
        self._paths = sorted(paths)

    def query(self, text: str, limit: int):
        return [(path, 1.0) for path in self._paths][:limit]

    def upsert(self, path: str, text: str) -> None:
        pass

    def remove(self, path: str) -> None:
        pass

    def reset(self) -> None:
        pass

    def count(self) -> int:
        return len(self._paths)


@pytest.fixture
def hybrid_client(client):
    for path, tags in NOTES.items():
        r = client.post("/api/note", json={"path": path, "content": "正文", "frontmatter": {"tags": tags}})
        assert r.status_code == 200, r.text
    # 向量库覆盖索引里的全部笔记（含夹具自带的示例笔记），另多登记一条索引里
    # 不存在的路径：模拟向量库残留的已删除笔记
    indexed = [note["path"] for note in deps.require_db().all_notes()]
    assert set(NOTES) <= set(indexed)
    deps.require_indexer().vector = _AllNotesBackend(list(indexed) + ["notes/工作/已删除.md"])
    return client


def _paths(client, params):
    r = client.get("/api/search", params=params)
    assert r.status_code == 200, r.text
    return sorted(h["path"] for h in r.json()["data"]["hits"])


def _compare(hybrid_client, query):
    """同一过滤条件下，hybrid 与纯操作符 FTS 的命中路径集合应完全相同。"""
    fts = _paths(hybrid_client, {"q": query.replace("zzzz", ""), "mode": "fts", "limit": 200})
    data = hybrid_client.get(
        "/api/search", params={"q": query, "mode": "hybrid", "limit": 200}
    ).json()["data"]
    assert data["vector"]["available"] is True, "向量后端未生效，用例失去意义"
    return fts, sorted(h["path"] for h in data["hits"])


@pytest.mark.parametrize(
    "query",
    [
        "zzzz path:notes/读书",
        "zzzz path:notes",
        "zzzz path:journal",  # 目录名大小写不同
        "zzzz path:notes/读",  # 只写到目录名的前半段
        "zzzz tag:读书/2026",
        "zzzz file:甲",
        "zzzz file:DAILY",  # 大小写不同
        "zzzz file:a_b",  # LIKE 通配符：下划线匹配任意单字符
        "zzzz file:a%b",  # LIKE 通配符：百分号匹配任意串
        "zzzz path:notes tag:Project/Alpha",
        "zzzz path:notes file:乙",
    ],
)
def test_hybrid_filters_match_fts(hybrid_client, query):
    fts, hybrid = _compare(hybrid_client, query)
    assert hybrid == fts


def test_hybrid_filter_returns_expected_notes(hybrid_client):
    def mine(query):  # 只看本用例创建的笔记，夹具自带的示例笔记不写进期望值
        return [p for p in _paths(hybrid_client, {"q": query, "mode": "hybrid"}) if p in NOTES]

    assert mine("zzzz path:notes/读书") == ["notes/读书/乙.md", "notes/读书/甲.md"]
    assert mine("zzzz tag:读书/2026") == [
        "Journal/daily.md",
        "notes/读书/乙.md",
        "notes/读书/甲.md",
    ]
    # 向量库里残留的、已从索引删除的笔记不得出现
    assert mine("zzzz path:notes/工作") == ["notes/工作/丙.md"]
