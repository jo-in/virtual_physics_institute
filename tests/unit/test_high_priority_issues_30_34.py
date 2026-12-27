"""Targeted regression tests for High-priority issues #30, #31, #32, #33, and #34."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from agentic_science_core import paper_resolver, persistence
from agentic_science_core.worker import DeliberationJob, RedisJobQueue
from agentic_science_sandbox.models import SandboxProfile
from agentic_science_sandbox.sandbox import _execute_python_sandbox
from vpi_physics import latex_extractor

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# Issue #30: RedisJobQueue crash between BLMOVE and SREM must not drop jobs or deadlock QUEUED_SET_KEY
# ---------------------------------------------------------------------------


class _FakeRedisNoLua:
    def __init__(self) -> None:
        self.lists: dict[str, list[bytes | str]] = {}
        self.sets: dict[str, set[str]] = {}

    async def sadd(self, key: str, value: str) -> int:
        s = self.sets.setdefault(key, set())
        if value in s:
            return 0
        s.add(value)
        return 1

    async def srem(self, key: str, value: str) -> int:
        s = self.sets.setdefault(key, set())
        if value in s:
            s.remove(value)
            return 1
        return 0

    async def rpush(self, key: str, value: bytes | str) -> int:
        lst = self.lists.setdefault(key, [])
        lst.append(value)
        return len(lst)

    async def lpush(self, key: str, value: bytes | str) -> int:
        lst = self.lists.setdefault(key, [])
        lst.insert(0, value)
        return len(lst)

    async def lrange(self, key: str, start: int, end: int) -> list[bytes | str]:
        lst = self.lists.get(key, [])
        if end == -1:
            return list(lst[start:])
        return list(lst[start : end + 1])

    async def lrem(self, key: str, count: int, value: bytes | str) -> int:
        lst = self.lists.get(key, [])
        removed = 0
        new_lst: list[bytes | str] = []
        for item in lst:
            if item == value and (count == 0 or removed < count):
                removed += 1
                continue
            new_lst.append(item)
        self.lists[key] = new_lst
        return removed


class _UnlockedLock:
    async def is_locked(self, session_id: str) -> bool:
        del session_id
        return False


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue30_requeue_inflight_recovers_job_when_queued_set_still_has_session_id() -> None:
    fake = _FakeRedisNoLua()
    queue = RedisJobQueue(client=fake)
    job = DeliberationJob.create("sess-crash-1", owner_id="alice")
    raw = job.to_json()

    # Simulate crash between BLMOVE (job moved to PROCESSING_KEY) and SREM (session_id still in QUEUED_SET_KEY).
    fake.lists[queue.PROCESSING_KEY] = [raw]
    fake.lists[queue.QUEUE_KEY] = []
    fake.sets[queue.QUEUED_SET_KEY] = {job.session_id}

    requeued = await queue.requeue_inflight(lock=_UnlockedLock())  # type: ignore[arg-type]
    assert requeued == 1
    assert fake.lists[queue.PROCESSING_KEY] == []
    assert fake.lists[queue.QUEUE_KEY] == [raw]
    assert job.session_id in fake.sets[queue.QUEUED_SET_KEY]

    # Lua script also inspects QUEUE_KEY rather than skipping LPUSH when SADD == 0.
    assert "LRANGE" in queue._REQUEUE_ITEM_LUA
    assert "cjson.decode" in queue._REQUEUE_ITEM_LUA


# ---------------------------------------------------------------------------
# Issue #31: DEFAULT_SQLITE_PATH outside src/ / site-packages/ & .dockerignore recursive rules
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue31_default_sqlite_path_outside_package_src_and_dockerignore_recursive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    core_src = (ROOT / "packages" / "agentic-science-core" / "src").resolve()
    assert core_src not in persistence.DEFAULT_SQLITE_PATH.resolve().parents

    monkeypatch.setenv("ASC_DATA_DIR", str(tmp_path / "runtime_data"))
    assert persistence._default_sqlite_path() == tmp_path / "runtime_data" / "agentic_science.db"

    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert "**/data/" in dockerignore
    assert "**/*.db" in dockerignore

    core_pyproject = (ROOT / "packages" / "agentic-science-core" / "pyproject.toml").read_text(
        encoding="utf-8"
    )
    assert 'exclude = ["src/data/**"]' in core_pyproject


# ---------------------------------------------------------------------------
# Issue #32: Frontend safety-gate UI state & project-switching staleness guards
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_issue32_frontend_safety_blocked_and_project_switch_guards() -> None:
    state_js = (ROOT / "static" / "js" / "state.js").read_text(encoding="utf-8")
    sse_js = (ROOT / "static" / "js" / "sse.js").read_text(encoding="utf-8")
    main_js = (ROOT / "static" / "js" / "main.js").read_text(encoding="utf-8")
    api_js = (ROOT / "static" / "js" / "api.js").read_text(encoding="utf-8")
    mcts_js = (ROOT / "static" / "js" / "mcts.js").read_text(encoding="utf-8")

    assert "safetyBlocked: false" in state_js
    assert "!state.safetyBlocked" in state_js
    assert "state.safetyBlocked = true" in sse_js
    assert "state.safetyBlocked = Boolean(snap.safety_blocked)" in main_js
    assert 'errorCode === "safety_blocked"' in main_js
    assert "state.savedSessions = []" in main_js
    assert "state.activeProjectId !== targetProjectId" in api_js
    assert "state.sessionId !== targetSessionId" in api_js
    assert "state.sessionId !== targetSessionId" in mcts_js


# ---------------------------------------------------------------------------
# Issue #33: Unbounded raw wire-byte DoS in _read_response_bounded & total fetch timeout
# ---------------------------------------------------------------------------


class _FakeDeflateBombResponse:
    is_stream_consumed = False
    headers = {"content-encoding": "deflate"}

    def __init__(self, chunk_count: int) -> None:
        self._chunk_count = chunk_count

    async def aiter_raw(self) -> Any:
        # 2-byte zlib header + repeated 5-byte empty stored deflate blocks (0 decompressed bytes)
        yield b"\x78\x9c"
        block = b"\x00\x00\x00\xff\xff" * 64  # 320 raw bytes -> 0 decompressed bytes
        for _ in range(self._chunk_count):
            yield block


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue33_read_response_bounded_rejects_zero_output_deflate_wire_flood() -> None:
    resp = _FakeDeflateBombResponse(chunk_count=20)  # 6,402 raw bytes, 0 output bytes
    with pytest.raises(paper_resolver.PaperResolutionError, match="wire size"):
        await paper_resolver._read_response_bounded(resp, max_bytes=1024, truncate=False)  # type: ignore[arg-type]


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue33_safe_fetch_and_latex_fetch_enforce_total_wall_clock_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_public_host(_host: str) -> list[str]:
        return ["93.184.216.34"]

    monkeypatch.setattr(paper_resolver, "_assert_public_host", _fake_public_host)
    monkeypatch.setattr(latex_extractor, "_assert_public_host", _fake_public_host)

    class _SlowStreamCtx:
        async def __aenter__(self) -> Any:
            await asyncio.sleep(1.0)
            return self

        async def __aexit__(self, *_a: Any) -> None:
            return None

    class _SlowClient:
        def stream(self, *_a: Any, **_kw: Any) -> _SlowStreamCtx:
            return _SlowStreamCtx()

    with pytest.raises(paper_resolver.PaperResolutionError, match="Timed out"):
        await paper_resolver._safe_fetch(
            "https://example.com/paper",
            http_client=_SlowClient(),  # type: ignore[arg-type]
            timeout=0.05,
        )

    with pytest.raises(latex_extractor.LatexExtractionError, match="Timed out"):
        await latex_extractor._safe_fetch_bytes(
            "https://arxiv.org/src/2401.00001",
            http_client=_SlowClient(),  # type: ignore[arg-type]
            timeout=0.05,
        )


# ---------------------------------------------------------------------------
# Issue #34: SandboxProfile allowed_modules & forbidden_submodules propagated to _SANDBOX_RUNNER
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue34_sandbox_profile_propagates_allowed_and_forbidden_modules_to_runner() -> None:
    # 1. Profile allowing `statistics` (not in default ALLOWED_MODULES) succeeds at runtime.
    stats_profile = SandboxProfile(
        domain_id="test_stats",
        allowed_modules=frozenset({"math", "statistics"}),
        forbidden_submodules=frozenset(),
        probe_modules=("math",),
    )
    code_ok = "import statistics\nassert statistics.mean([1, 2, 3]) == 2\n"
    res_ok = _execute_python_sandbox(
        code_ok,
        prover="python",
        engine_used="python-profile",
        display_code=code_ok,
        timeout_seconds=10.0,
        require_assertion=True,
        profile=stats_profile,
    )
    assert res_ok.status == "VERIFIED", res_ok.stderr

    # 2. Profile narrowing allowed_modules (excluding `mpmath`) rejects `mpmath` even if AST is bypassed.
    narrow_profile = SandboxProfile(
        domain_id="test_narrow",
        allowed_modules=frozenset({"math"}),
        forbidden_submodules=frozenset({"math.nonexistent_sub"}),
        probe_modules=("math",),
    )
    code_blocked = "import mpmath\nassert float(mpmath.sin(0)) == 0.0\n"
    res_blocked = _execute_python_sandbox(
        code_blocked,
        prover="python",
        engine_used="python-profile",
        display_code=code_blocked,
        timeout_seconds=10.0,
        require_assertion=True,
        profile=narrow_profile,
    )
    assert res_blocked.status == "FAILED"


@pytest.mark.unit
def test_issue34_physics_domain_sandbox_profile_allows_sympy_and_scipy() -> None:
    from vpi_physics.plugin import PhysicsDomainPlugin

    physics_profile = PhysicsDomainPlugin().sandbox_profile
    code = (
        "import sympy as sp\n"
        "from scipy import integrate\n"
        "x = sp.Symbol('x', real=True)\n"
        "assert sp.simplify(sp.sin(x)**2 + sp.cos(x)**2 - 1) == 0\n"
        "val, _ = integrate.quad(lambda t: t, 0.0, 1.0)\n"
        "assert abs(val - 0.5) < 1e-9\n"
    )
    res = _execute_python_sandbox(
        code,
        prover="sympy",
        engine_used="sympy",
        display_code=code,
        timeout_seconds=10.0,
        require_assertion=True,
        profile=physics_profile,
    )
    assert res.status == "VERIFIED", res.stderr


@pytest.mark.unit
def test_issue31_persistence_store_respects_dynamic_asc_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ASC_DATABASE_URL", raising=False)
    monkeypatch.delenv("VPI_DATABASE_URL", raising=False)
    data_dir = tmp_path / "dynamic_data_dir"
    monkeypatch.setenv("ASC_DATA_DIR", str(data_dir))
    store = persistence.PersistenceStore(seed_defaults=False)
    try:
        assert store.database_url == f"sqlite:///{data_dir / 'agentic_science.db'}"
    finally:
        store.close()
