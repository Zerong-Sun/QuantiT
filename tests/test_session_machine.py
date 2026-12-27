"""Parity between batch replay, live stepping, and restarted checkpoints."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from quantit.research.hk_matrix import call_exit, flex_calls
from quantit.research.session_machine import (
    CallExitMachine,
    ForwardJournalMachine,
    registration_action,
    replay_call_exit,
    step_call_path,
)

HK = ZoneInfo("Asia/Hong_Kong")


def _flex_reason(prices):
    peak = prices[0]
    for age in range(1, call_exit.WINDOW + 1):
        peak, reason = call_exit.decide(prices[0], peak, prices[age - 1], age)
        if reason:
            return reason, age
    raise AssertionError("no decision")


@pytest.mark.parametrize("prices", [
    [.20, .17, .22] + [.35] * 11,
    [.20, .25, None, .225, .19] + [.20] * 9,
    [.2] + [None] * 12 + [.16],
    [.2, .3, .25, None, None, None, .36] + [.2] * 7,
])
def test_call_exit_replay_matches_helper_and_flex_calls(prices):
    reason, due = _flex_reason(prices)
    machine_reason, machine_due, _ = replay_call_exit(prices, "flex10")
    assert (machine_reason, machine_due) == (reason, due)
    filled = flex_calls._exit(prices, "flex10")
    assert filled[0] == reason and filled[1] == due


def test_step_restart_matches_batch_replay():
    prices = [.20, .25, None, .225, .19] + [.20] * 9
    batch = step_call_path(prices, "flex10")
    restarted = step_call_path(prices, "flex10", restart_at=3)
    assert [row["reason"] for row in batch] == [row["reason"] for row in restarted]
    assert batch[-1]["reason"] == "trail"


def test_checkpoint_is_json_and_rejects_look_ahead_and_reorder():
    machine = CallExitMachine(0.2)
    machine.apply({"ts": "2026-12-28T16:00:00+08:00", "kind": "close", "close": 0.21, "session": "2026-12-28"})
    blob = machine.dumps()
    restored = CallExitMachine.restore(blob)
    assert restored.state["peak"] == machine.state["peak"]
    with pytest.raises(ValueError, match="timestamp-ordered"):
        restored.apply({"ts": "2026-12-27T16:00:00+08:00", "kind": "close", "close": 0.3})
    with pytest.raises(ValueError, match="look-ahead"):
        machine.apply({
            "ts": "2026-12-29T16:00:00+08:00",
            "asof": "2026-12-30T16:00:00+08:00",
            "kind": "close",
            "close": 0.19,
        })


def test_forward_gap_register_settle_parity_with_restart():
    cutoff = datetime(2026, 12, 29, 9, 0, tzinfo=HK)
    events = [
        {"ts": "2026-12-28T16:40:00+08:00", "kind": "clock", "track": "put", "day": "2026-12-28",
         "through": "2026-12-28", "cutoff": cutoff.isoformat()},
        {"ts": "2026-12-28T16:41:00+08:00", "kind": "signal", "track": "put", "day": "2026-12-28",
         "entry": "2026-12-29", "due": "2027-01-06", "contract": "12345/2026-10-01"},
        {"ts": "2026-12-29T10:00:00+08:00", "kind": "clock", "track": "ic", "day": "2026-12-28",
         "through": "2026-12-29", "cutoff": cutoff.isoformat()},
        {"ts": "2027-01-06T16:40:00+08:00", "kind": "settle", "track": "put", "day": "2026-12-28",
         "status": "settled", "exit": "2027-01-06", "net": 0.01},
    ]
    batch = ForwardJournalMachine()
    batch_decisions = batch.replay(events)
    stepped = ForwardJournalMachine()
    stepped_decisions = []
    for i, event in enumerate(events):
        if i == 2:
            stepped = ForwardJournalMachine.restore(stepped.dumps())
            stepped.apply({"ts": "2026-12-29T09:30:00+08:00", "kind": "restart"})
        stepped_decisions.append(stepped.apply(event))
    assert [d["action"] for d in batch_decisions] == [d["action"] for d in stepped_decisions]
    assert batch.state["gaps"] == stepped.state["gaps"] == ["ic:2026-12-28"]
    assert batch.state["settlements"] == stepped.state["settlements"]
    with pytest.raises(ValueError, match="backfilled"):
        gapped = ForwardJournalMachine()
        gapped.apply(events[2])
        gapped.apply({"ts": "2026-12-29T10:01:00+08:00", "kind": "signal", "track": "ic",
                      "day": "2026-12-28", "entry": "2026-12-29", "due": "2027-01-26"})


def test_registration_action_matches_forward_cutoff_rules():
    cutoff = datetime(2026, 12, 29, 9, 0, tzinfo=HK)
    assert registration_action(datetime(2026, 12, 28, 16, 40, tzinfo=HK), cutoff, "2026-12-28", "2026-12-28") == "register"
    assert registration_action(datetime(2026, 12, 29, 9, 0, tzinfo=HK), cutoff, "2026-12-28", "2026-12-29") == "gap"
    assert registration_action(datetime(2026, 12, 28, 16, 40, tzinfo=HK), cutoff, "2026-12-24", "2026-12-28") == "wait"
