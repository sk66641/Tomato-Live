import pytest

from app import entrypoint


def test_entrypoint_migrates_and_seeds_before_starting_server(monkeypatch):
    events = []

    async def seed_evaluation():
        events.append("seed")

    class FakeEngine:
        async def dispose(self):
            events.append("dispose")

    monkeypatch.setattr(entrypoint.settings, "open_evaluation", True)
    monkeypatch.setattr(entrypoint, "engine", FakeEngine())
    monkeypatch.setattr(
        entrypoint.command,
        "upgrade",
        lambda *_args: events.append("migrate"),
    )
    monkeypatch.setattr(entrypoint, "seed_evaluation_data", seed_evaluation)
    monkeypatch.setattr(
        entrypoint.uvicorn,
        "run",
        lambda *_args, **_kwargs: events.append("server"),
    )

    entrypoint.main()

    assert events == ["migrate", "seed", "dispose", "server"]


def test_entrypoint_disposes_engine_and_stops_if_evaluation_seed_fails(monkeypatch):
    events = []

    async def fail_seed():
        events.append("seed")
        raise RuntimeError("seed failed")

    class FakeEngine:
        async def dispose(self):
            events.append("dispose")

    monkeypatch.setattr(entrypoint.settings, "open_evaluation", True)
    monkeypatch.setattr(
        entrypoint.command,
        "upgrade",
        lambda *_args: events.append("migrate"),
    )
    monkeypatch.setattr(entrypoint, "seed_evaluation_data", fail_seed)
    monkeypatch.setattr(entrypoint, "engine", FakeEngine())
    monkeypatch.setattr(
        entrypoint.uvicorn,
        "run",
        lambda *_args, **_kwargs: pytest.fail("server started after seed failure"),
    )

    with pytest.raises(RuntimeError, match="seed failed"):
        entrypoint.main()

    assert events == ["migrate", "seed", "dispose"]


def test_entrypoint_does_not_start_server_when_migration_fails(monkeypatch):
    def fail_migration(*_args):
        raise RuntimeError("migration failed")

    monkeypatch.setattr(entrypoint.command, "upgrade", fail_migration)
    monkeypatch.setattr(
        entrypoint.uvicorn,
        "run",
        lambda *_args, **_kwargs: pytest.fail("server started after failed migration"),
    )

    with pytest.raises(RuntimeError, match="migration failed"):
        entrypoint.main()
