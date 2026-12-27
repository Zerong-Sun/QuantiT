"""Deterministic, timestamp-ordered session state for replay and forward stepping.

The same transitions run in batch historical replay and in live/forward
stepping. Checkpoints are JSON-serializable so a process can restart mid-run
and continue with identical decisions. Events after the decision timestamp
are rejected; missing marks never look ahead.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json

from quantit.research.hk_matrix import call_exit

VERSION = 1


def _stamp(value) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("session timestamps must be timezone-aware")
        return value.isoformat()
    text = str(value)
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError("session timestamps must be timezone-aware")
    return parsed.isoformat()


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("session timestamps must be timezone-aware")
    return parsed


class SessionMachine:
    """Strictly ordered event machine with a JSON checkpoint."""

    def __init__(self, kind: str, state: dict | None = None, last_ts: str | None = None):
        self.kind = kind
        self.state = state if state is not None else {}
        self.last_ts = last_ts
        self.log: list[dict] = []

    def checkpoint(self) -> dict:
        blob = {
            "version": VERSION,
            "kind": self.kind,
            "last_ts": self.last_ts,
            "state": deepcopy(self.state),
            "log": deepcopy(self.log),
        }
        json.dumps(blob, allow_nan=False)
        return blob

    def dumps(self) -> str:
        return json.dumps(self.checkpoint(), ensure_ascii=False, allow_nan=False, separators=(",", ":"))

    @classmethod
    def restore(cls, blob: dict | str) -> "SessionMachine":
        data = json.loads(blob) if isinstance(blob, str) else blob
        if data.get("version") != VERSION:
            raise ValueError("unsupported session checkpoint")
        kind = data.get("kind")
        target = {"call_exit": CallExitMachine, "forward_journal": ForwardJournalMachine}.get(kind, cls)
        if target is CallExitMachine:
            machine = CallExitMachine(
                data["state"]["buy"],
                policy=data["state"].get("policy", call_exit.FLEX),
                state=deepcopy(data.get("state") or {}),
                last_ts=data.get("last_ts"),
            )
        elif target is ForwardJournalMachine:
            machine = ForwardJournalMachine(
                state=deepcopy(data.get("state") or {}),
                last_ts=data.get("last_ts"),
            )
        else:
            machine = SessionMachine(kind, state=deepcopy(data.get("state") or {}), last_ts=data.get("last_ts"))
        machine.log = deepcopy(data.get("log") or [])
        return machine

    def apply(self, event: dict) -> dict:
        ts = _stamp(event["ts"])
        if self.last_ts is not None and _parse(ts) < _parse(self.last_ts):
            raise ValueError("events must be strictly timestamp-ordered")
        if event.get("asof") and _parse(_stamp(event["asof"])) > _parse(ts):
            raise ValueError("look-ahead event rejected")
        decision = self._transition(event, ts)
        record = {"ts": ts, "kind": event["kind"], "decision": decision}
        self.log.append(record)
        self.last_ts = ts
        return decision

    def replay(self, events: list[dict]) -> list[dict]:
        return [self.apply(event) for event in events]

    def _transition(self, event: dict, ts: str) -> dict:
        raise NotImplementedError


def registration_action(stamp, cutoff, day: str, through: str) -> str:
    """Classify a forward registration slot: gap, register, or wait.

    Matches HK-Matrix-F1: past cutoff is a missed day and is never backfilled;
    only the latest completed session can still register.
    """
    stamp_ts = stamp if isinstance(stamp, datetime) else datetime.fromisoformat(str(stamp))
    cutoff_ts = cutoff if isinstance(cutoff, datetime) else datetime.fromisoformat(str(cutoff))
    if stamp_ts.tzinfo is None or cutoff_ts.tzinfo is None:
        raise ValueError("registration clocks must be timezone-aware")
    if stamp_ts >= cutoff_ts:
        return "gap"
    if day == through:
        return "register"
    return "wait"


class CallExitMachine(SessionMachine):
    """Close-only AA call exits. Restarting from a checkpoint keeps the same path."""

    def __init__(self, buy: float, policy: str = call_exit.FLEX, state: dict | None = None,
                 last_ts: str | None = None):
        payload = state or {
            "buy": float(buy),
            "policy": policy,
            "peak": float(buy),
            "age": 0,
            "reason": None,
            "exit_signal": None,
            "pending_sell": False,
        }
        super().__init__("call_exit", payload, last_ts)

    def _transition(self, event: dict, ts: str) -> dict:
        kind = event["kind"]
        if kind == "restart":
            return {"action": "resume", "reason": self.state["reason"], "age": self.state["age"]}
        if kind != "close":
            raise ValueError(f"unsupported call-exit event {kind}")
        if self.state["reason"]:
            self.state["pending_sell"] = True
            return {
                "action": "sell",
                "reason": self.state["reason"],
                "exit_signal": self.state["exit_signal"],
                "age": self.state["age"],
            }
        self.state["age"] = int(self.state["age"]) + 1
        close = event.get("close")
        policy = self.state["policy"]
        if policy == call_exit.FLEX:
            peak, reason = call_exit.decide(
                self.state["buy"], self.state["peak"], close, self.state["age"]
            )
            self.state["peak"] = peak
        elif policy in {call_exit.FIXED, "fixed3", "fixed10"}:
            window = 3 if policy == "fixed3" else call_exit.WINDOW
            reason = "limit" if self.state["age"] >= window else None
        else:
            raise ValueError("unknown call policy")
        if reason:
            self.state["reason"] = reason
            self.state["exit_signal"] = event.get("session") or ts
            self.state["pending_sell"] = True
            return {
                "action": "arm_exit",
                "reason": reason,
                "exit_signal": self.state["exit_signal"],
                "age": self.state["age"],
            }
        return {"action": "hold", "reason": None, "age": self.state["age"], "peak": self.state["peak"]}


class ForwardJournalMachine(SessionMachine):
    """Cutoff, gap, settlement, and restart decisions for HK prospective samples."""

    def __init__(self, state: dict | None = None, last_ts: str | None = None):
        payload = state or {"registered": {}, "gaps": [], "settlements": [], "needed": []}
        super().__init__("forward_journal", payload, last_ts)

    def _transition(self, event: dict, ts: str) -> dict:
        kind = event["kind"]
        if kind == "restart":
            return {"action": "resume", "registered": len(self.state["registered"]), "gaps": len(self.state["gaps"])}
        if kind == "clock":
            action = registration_action(event["ts"], event["cutoff"], event["day"], event["through"])
            key = f"{event['track']}:{event['day']}"
            if key in self.state["registered"] or key in self.state["gaps"]:
                return {"action": "already_recorded", "key": key}
            if action == "gap":
                self.state["gaps"].append(key)
                return {"action": "gap", "key": key}
            if action == "register":
                self.state["needed"].append(key)
                return {"action": "register", "key": key}
            return {"action": "wait", "key": key}
        if kind == "signal":
            key = f"{event['track']}:{event['day']}"
            if key in self.state["gaps"]:
                raise ValueError("missed sessions cannot be backfilled")
            self.state["registered"][key] = {
                "entry": event["entry"],
                "due": event["due"],
                "contract": event.get("contract"),
            }
            if key in self.state["needed"]:
                self.state["needed"].remove(key)
            return {"action": "signal", "key": key}
        if kind == "settle":
            key = f"{event['track']}:{event['day']}"
            if key not in self.state["registered"]:
                raise ValueError("cannot settle an unregistered sample")
            outcome = {
                "key": key,
                "status": event["status"],
                "exit": event.get("exit"),
                "net": event.get("net"),
            }
            self.state["settlements"].append(outcome)
            return {"action": "settle", **outcome}
        raise ValueError(f"unsupported forward event {kind}")


def replay_call_exit(prices: list, policy: str) -> tuple:
    """Batch helper used by historical call-exit replay. Same decisions as stepping."""
    if not prices:
        raise ValueError("missing entry price")
    buy = prices[0]
    if buy is None:
        raise ValueError("missing entry price")
    machine = CallExitMachine(buy, policy=policy if policy != "flex10" else call_exit.FLEX)
    if policy == "flex10":
        machine.state["policy"] = call_exit.FLEX
    elif policy in {"fixed3", "fixed10"}:
        machine.state["policy"] = policy
    due = None
    reason = None
    window = call_exit.WINDOW if policy != "fixed3" else 3
    if policy == "flex10":
        for age in range(1, call_exit.WINDOW + 1):
            decision = machine.apply({
                "ts": f"2026-01-{age:02d}T16:00:00+08:00",
                "kind": "close",
                "session": f"age-{age}",
                "close": prices[age - 1],
            })
            if decision["reason"]:
                due = age
                reason = decision["reason"]
                break
        if due is None:
            raise ValueError("no decision by T+9")
    elif policy in {"fixed3", "fixed10"}:
        due = window
        reason = "limit"
        for age in range(1, window + 1):
            machine.apply({
                "ts": f"2026-01-{age:02d}T16:00:00+08:00",
                "kind": "close",
                "session": f"age-{age}",
                "close": prices[age - 1] if age - 1 < len(prices) else None,
            })
    else:
        raise ValueError("unknown call policy")
    return reason, due, machine


def observe_flex_position(pos: dict, close, day) -> tuple:
    """Advance one frozen close on a live/paper AA call using the shared machine."""
    machine = CallExitMachine(
        pos["buy"],
        policy=call_exit.FLEX,
        state={
            "buy": float(pos["buy"]),
            "policy": call_exit.FLEX,
            "peak": float(pos.get("peak") or pos["buy"]),
            "age": int(pos["age"]) - 1,
            "reason": None,
            "exit_signal": None,
            "pending_sell": False,
        },
    )
    session = str(day)
    try:
        stamp = _stamp(session if "T" in session else f"{session[:10]}T16:00:00+08:00")
    except ValueError:
        stamp = f"2026-01-{max(int(pos['age']), 1):02d}T16:00:00+08:00"
    decision = machine.apply({"ts": stamp, "kind": "close", "session": session, "close": close})
    peak, reason = machine.state["peak"], decision["reason"]
    checked_peak, checked_reason = call_exit.decide(pos["buy"], pos.get("peak"), close, pos["age"])
    if (peak, reason) != (checked_peak, checked_reason):
        raise ValueError("call-exit machine diverged from the close-only helper")
    return peak, reason


def step_call_path(prices: list, policy: str, restart_at: int | None = None) -> list[dict]:
    """Step a call-exit path, optionally restoring from a checkpoint mid-run."""
    machine = CallExitMachine(prices[0], policy=call_exit.FLEX if policy == "flex10" else policy)
    decisions = []
    for age in range(1, min(len(prices), call_exit.WINDOW) + 1):
        if restart_at is not None and age == restart_at:
            machine = CallExitMachine.restore(machine.dumps())
            machine.apply({"ts": f"2026-01-{age:02d}T15:00:00+08:00", "kind": "restart"})
        decisions.append(machine.apply({
            "ts": f"2026-01-{age:02d}T16:00:00+08:00",
            "kind": "close",
            "session": f"age-{age}",
            "close": prices[age - 1],
        }))
        if decisions[-1]["reason"]:
            break
    return decisions
