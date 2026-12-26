"""Configuration, from environment variables only. The secret is read here and never logged or written anywhere.

OPERATOR_SECRET        the endpoint's signing secret from Sim Hours (the whsec_... value). Required: with no secret,
                       or one that is not a usable key, the server refuses to start (and every POST is refused).
OPERATOR_PORT          port to listen on (default 8787; keep it fixed so the tunnel command never changes)
OPERATOR_DATA_DIR      where the endpoint's SQLite, opagent's state.db, the run's registry copy and traces live
                       (default operator_endpoint/data; gitignored; it holds the world's run credential once a run
                       sends one, so never commit or share it). ONE RUN PER DATA DIR (see OPERATOR_NEW_RUN).
OPERATOR_NEW_RUN       what to do when a run start names a run other than the one this data dir already holds:
                       refuse (default: start_session answers accepted false with the reason, a start sent as an event
                       gets 503; /health shows run_refused, nothing stored)
                       | archive (move the old run's state into <data dir>/archive/ and start clean). A dir whose run has
                       ended, was stopped by the contract's stop, or holds no work yet (only a contract check's start and
                       ticks) is archived quietly either way.
OPERATOR_CONTRACT_MAP  the contract map (default operator_endpoint/contract_map.yaml)
OPERATOR_REGISTRY      the registry copied into the data dir on first start (default <repo>/registry)
OPERATOR_WORLD_URL     the world's MCP URL, if the contract does not send it in the run-start event
OPERATOR_WORLD_TOKEN   the world's credential for that URL, same condition (a run token, not the whsec_ secret)
OPERATOR_MODEL         claude (DEFAULT: the student's decision for Friday; Claude through the Claude Code CLI, logged
                       in as the student on this PC) | scripted (no model calls: tests and the fake market set it)
OPERATOR_MODEL_MAX_CALLS  hard cap on model calls per run (default 300; kept in the data dir, so a restart does not
                       reset it); past it each step gets an empty plan and the owner is told once
OPERATOR_MODEL_TIMEOUT_S  seconds one model call may take before it counts as failed (default 120)
OPERATOR_MAX_SKEW_S    signature window in seconds (default 300, as Sim Hours)
OPERATOR_TICK_S        wall-clock seconds between background ticks when no event arrives (default 20; 0 = off)
OPERATOR_WORLD_TIMEOUT_S  seconds to wait for one world call (default 45; Sim Hours' p90 was 30 s in Week 2)
OPERATOR_LOOKUP_SETTLE_S  after a write whose outcome is unknown, a lookup that says "not found" is trusted only this
                       many wall seconds after that attempt (default 2 x the world timeout): a provider may still
                       be finishing the first call
OPERATOR_GET_MCP       405 (default, MCP stateless JSON mode: no stream on GET) | describe (Week 2's behaviour: GET on
                       /mcp answers 200 with a short JSON description; use it if Check health needs a 200 on GET)
OPERATOR_RUN_DAYS      how many sales-week days this run lasts, if the start does not say it (session.run_length; default: the weeks
                       of the owner's goal). Just before that time every team that is still open gets a right stage
                       or goes to the owner with a reason; set it to the run's real length or that comes too late.
OPERATOR_STANDING_YES  1: what the owner's written rules allow goes out without waiting for a yes to each item: a message, the price in force,
                       a call at an open time, an order at the price in force after a customer's clear yes. Discounts, free pilots, doubts
                       and anything unusual still wait. Default 0: everything waits, as the owner entry says (AUTONOMY.md)
OPERATOR_CACHE_DIR     a folder outside the project in which readings of the same brief, rules and tools are kept, so that a second run with
                       the same papers starts at once (default: none kept)
OPERATOR_RELAY_URL     Sim Hours' relay (https://<sim hours>/api/mcp/relay) for an endpoint registered with transport "relay": this
                       process asks there for work, so no tunnel and no public address is needed (relay.py)
OPERATOR_RELAY_KEY_FILE  the file that holds the relay key, outside this project. With both set OPERATOR_SECRET may be left out:
                       nothing is signed over the relay, and the local door gets a secret nobody knows
OPERATOR_RUN_ID        run id for opagent's traces when the run-start event gives none (default "market-week")
"""
from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path

PKG = Path(__file__).resolve().parent
ROOT = PKG.parent


@dataclass
class Config:
    secret: str
    port: int
    data_dir: Path
    contract_map: Path
    registry_src: Path
    world_url: str | None
    world_token: str | None
    model: str
    max_skew: int
    tick_s: float
    world_timeout: float
    run_id: str
    new_run: str = "refuse"
    lookup_settle_s: float = 90.0
    get_mcp: str = "405"
    model_max_calls: int = 0             # 0: by the size of the market and the length of the run (bridge.max_model_calls)
    model_parallel: int = 4
    model_timeout_s: float = 120.0
    run_days: float | None = None
    relay_url: str | None = None
    standing_yes: bool = False
    cache_dir: Path | None = None
    relay_key_file: Path | None = None

    @classmethod
    def from_env(cls, env=None) -> "Config":
        e = os.environ if env is None else env
        timeout = float(e.get("OPERATOR_WORLD_TIMEOUT_S", "45"))
        relay = e.get("OPERATOR_RELAY_URL") or None
        return cls(secret=e.get("OPERATOR_SECRET") or (secrets.token_urlsafe(32) if relay else ""),
                   port=int(e.get("OPERATOR_PORT", "8787")),
                   data_dir=Path(e.get("OPERATOR_DATA_DIR") or PKG / "data"),
                   contract_map=Path(e.get("OPERATOR_CONTRACT_MAP") or PKG / "contract_map.yaml"),
                   registry_src=Path(e.get("OPERATOR_REGISTRY") or ROOT / "registry"),
                   world_url=e.get("OPERATOR_WORLD_URL") or None,
                   world_token=e.get("OPERATOR_WORLD_TOKEN") or None,
                   model=e.get("OPERATOR_MODEL", "claude").strip().lower() or "claude",
                   max_skew=int(e.get("OPERATOR_MAX_SKEW_S", "300")),
                   tick_s=float(e.get("OPERATOR_TICK_S", "20")),
                   world_timeout=timeout,
                   run_id=e.get("OPERATOR_RUN_ID", "market-week"),
                   new_run=(e.get("OPERATOR_NEW_RUN") or "refuse").strip().lower(),
                   lookup_settle_s=float(e.get("OPERATOR_LOOKUP_SETTLE_S", str(2 * timeout))),
                   get_mcp=(e.get("OPERATOR_GET_MCP") or "405").strip().lower(),
                   model_max_calls=int(e.get("OPERATOR_MODEL_MAX_CALLS", "0")),
                   model_parallel=int(e.get("OPERATOR_MODEL_PARALLEL", "4")),
                   model_timeout_s=float(e.get("OPERATOR_MODEL_TIMEOUT_S", "120")),
                   run_days=float(e["OPERATOR_RUN_DAYS"]) if e.get("OPERATOR_RUN_DAYS") else None,
                   relay_url=relay,
                   standing_yes=(e.get("OPERATOR_STANDING_YES") or "0").strip().lower() in ("1", "true", "yes", "on"),
                   cache_dir=Path(e["OPERATOR_CACHE_DIR"]) if e.get("OPERATOR_CACHE_DIR") else None,
                   relay_key_file=Path(e["OPERATOR_RELAY_KEY_FILE"]) if e.get("OPERATOR_RELAY_KEY_FILE") else None)

    def relay_key(self) -> str:
        """The relay key from its file (Windows' editors may put a mark in front of the text)."""
        return self.relay_key_file.read_text(encoding="utf-8-sig").strip()

    def problems(self) -> list[str]:
        """Settings the server must refuse to start with (never echoes the secret)."""
        from .signing import check_secret
        out = []
        why = check_secret(self.secret)
        if why:
            out.append(f"OPERATOR_SECRET: {why}")
        if self.model not in ("claude", "scripted"):
            out.append(f"OPERATOR_MODEL must be claude or scripted, not {self.model!r}")
        if self.new_run not in ("refuse", "archive"):
            out.append(f"OPERATOR_NEW_RUN must be refuse or archive, not {self.new_run!r}")
        if self.get_mcp not in ("405", "describe"):
            out.append(f"OPERATOR_GET_MCP must be 405 or describe, not {self.get_mcp!r}")
        if not 1 <= self.model_parallel <= 16:
            out.append(f"OPERATOR_MODEL_PARALLEL must be 1 to 16, not {self.model_parallel}")
        if self.run_days is not None and not self.run_days > 0:
            out.append("OPERATOR_RUN_DAYS must be more than 0")
        return out + self._relay_problems()

    def _relay_problems(self) -> list[str]:
        if not self.relay_url and not self.relay_key_file:
            return []
        if not (self.relay_url and self.relay_key_file):
            return ["OPERATOR_RELAY_URL and OPERATOR_RELAY_KEY_FILE belong together: set both or none"]
        out = []
        if not re.match(r"https://[^/]|http://(?:127\.0\.0\.1|localhost)[:/]", self.relay_url):
            out.append("OPERATOR_RELAY_URL must begin with https://: the key goes with every question")
        if self.relay_key_file.resolve().is_relative_to(ROOT):
            out.append("OPERATOR_RELAY_KEY_FILE must be outside this project, so that the key is never shared with it")
        elif not self.relay_key_file.is_file():
            out.append(f"OPERATOR_RELAY_KEY_FILE: there is no file {self.relay_key_file}")
        elif not re.fullmatch(r"swrelay\.v1\.[^\s.]+\.\S+", self.relay_key()):
            out.append("OPERATOR_RELAY_KEY_FILE does not hold a relay key (swrelay.v1. and two parts, nothing else in the file)")
        return out

    def public(self) -> dict:
        """What may be shown on /health or in logs: never the secret or the token."""
        return {"port": self.port, "secret_set": bool(self.secret), "contract_map": self.contract_map.name,
                "model": self.model, "model_max_calls": self.model_max_calls or "by the size of the run", "model_parallel": self.model_parallel, "new_run": self.new_run, "standing_yes": self.standing_yes,
                "world_url_from_env": bool(self.world_url), "way_in": "relay" if self.relay_url else "public address"}
