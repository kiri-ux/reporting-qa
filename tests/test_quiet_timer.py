import asyncio

import app.main as main


def test_quiet_timer_runs_outside_the_request(monkeypatch):
    seen = []

    async def fake(batch_id):
        seen.append(batch_id)

    monkeypatch.setattr(main, "_finish_when_quiet", fake)

    async def go():
        main._start_quiet_timer(7)
        assert len(main._QUIET_TIMERS) == 1
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    asyncio.run(go())
    assert seen == [7]
    assert not main._QUIET_TIMERS


def test_inbound_webhooks_do_not_hold_the_request_open_for_the_timer():
    import inspect
    src = inspect.getsource(main)
    assert "add_task(_finish_when_quiet" not in src
