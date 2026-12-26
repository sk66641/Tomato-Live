import pytest

from app import entrypoint


def test_entrypoint_migrates_and_seeds_before_starting_server(monkeypatch):
    events = []

    async def seed_demo():
        events.append("seed")

    monkeypatch.setattr(entrypoint.settings, "demo_mode", True)
    monkeypatch.setattr(
        entrypoint.command,
        "upgrade",
        lambda *_args: events.append("migrate"),
    )
    monkeypatch.setattr(entrypoint, "seed_demo_data", seed_demo)
    monkeypatch.setattr(
        entrypoint.uvicorn,
        "run",
        lambda *_args, **_kwargs: events.append("server"),
    )

    entrypoint.main()

    assert events == ["migrate", "seed", "server"]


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
