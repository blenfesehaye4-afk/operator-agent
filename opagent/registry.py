"""Registries: owner, products and agents are YAML entries checked against JSON schemas.

An entry that fails its schema is never given to an agent: it is left out and reported in `errors`.
An entry lives in `<kind>/<id>.yaml`; a newer version may lie beside it in `<kind>/v<N>/<id>.yaml`. The highest version is
the one in force (`in_force`), for reading, for publishing and for the history alike.
Agent records may `extends` a base record; dicts merge key by key, lists and scalars replace.
Entries are re-read when their files change, so an owner's change applies from the next step.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import jsonschema
import yaml

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "registry" / "schemas"
KINDS = {"owners": "owner", "products": "product", "agents": "agent",
         "discovery": "discovery", "learned": "learned",       # discovery checklist; rules learned from the owner's people
         "rulekinds": "rulekinds"}                             # G33: kinds of learned rule that code can check
RUNNABLE_AGENT_FIELDS = ("role", "goal", "instructions", "model", "tools", "context_recipe")


def _schema(kind: str) -> dict:
    return json.loads((SCHEMA_DIR / f"{kind}.schema.json").read_text(encoding="utf-8"))


# A file of these that cannot be read must not lift the owner's rules: the last version that could be read stays in force
# (and the error is reported). A product or an agent that cannot be read is out of use instead: nothing is sold or run by it.
KEEPS_THE_LAST = ("owners", "learned")


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def entry_hash(entry: dict) -> str:
    return hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()[:12]


def pilot_places(product: dict | None) -> float:
    """How many pilots of this product may run at once. No number from the owner means no limit of ours: every order still
    waits for the owner's yes, and a limit nobody set would turn a paying team away."""
    n = ((product or {}).get("capacity") or {}).get("pilots_at_once", 1)
    return float("inf") if n is None else n


def limits_of(product: dict) -> list[dict]:
    """A product's limits in one shape: {id, say, record, file, asks}. An entry may still write a limit as one sentence;
    then that sentence is both the record and what a prospect is told."""
    return [{"id": f"limit-{i + 1}", "say": x, "record": x} if isinstance(x, str) else x
            for i, x in enumerate(product["limits"])]


# --- which file of an entry is in force ---------------------------------------------------------------------------------
def _versions_of(folder: Path, name: str) -> list[tuple[int, Path]]:
    """Every file that holds a version of this entry, with the version it claims to hold. A file in v<N>/ holds version
    N; the main file says so itself (a main file that cannot be read counts as version 0)."""
    out = [(int(p.parent.name[1:]), p) for p in folder.glob(f"v*/{name}") if re.fullmatch(r"v\d+", p.parent.name)]
    main = folder / name
    if main.exists():
        n = 0
        if out:                                  # only a choice between files needs to know the main file's version
            try:
                n = int(_raw(main)["version"])
            except (yaml.YAMLError, KeyError, TypeError, ValueError):
                pass
        out.append((n, main))
    return sorted(out, key=lambda x: (x[0], x[1] == main))


def _has_version(path: Path) -> bool:
    try:
        return int(_raw(path)["version"]) > 0
    except (yaml.YAMLError, KeyError, TypeError, ValueError):
        return False


def in_force(reg_dir: str | Path, folder: str) -> list[Path]:
    """The file in force of every entry of one kind, by entry name."""
    d = Path(reg_dir) / folder
    return [_versions_of(d, n)[-1][1] for n in sorted({p.name for p in [*d.glob("*.yaml"), *d.glob("v*/*.yaml")]})]


def entry_path(reg_dir: str | Path, folder: str, entry_id: str) -> Path:
    """The file in force of one entry (the main path when there is no such entry yet)."""
    d = Path(reg_dir) / folder
    found = _versions_of(d, f"{entry_id}.yaml")
    return found[-1][1] if found else d / f"{entry_id}.yaml"


@dataclass
class Registry:
    root: Path
    owners: dict = field(default_factory=dict)
    products: dict = field(default_factory=dict)
    agents: dict = field(default_factory=dict)
    discovery: dict = field(default_factory=dict)
    learned: dict = field(default_factory=dict)
    rulekinds: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    _stamp: tuple = ()

    @classmethod
    def load(cls, root: str | Path) -> "Registry":
        r = cls(Path(root))
        r.reload(force=True)
        return r

    def _files(self):
        return sorted(p for d in KINDS for g in ("*.yaml", "v*/*.yaml") for p in (self.root / d).glob(g))

    def reload(self, force: bool = False) -> bool:
        """Re-read entries if any file changed. Returns True when it re-read."""
        stamp = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in self._files())
        if not force and stamp == self._stamp:
            return False
        self._stamp = stamp
        self.owners, self.products, self.errors = {}, {}, []
        self.discovery, self.learned, self.rulekinds = {}, {}, {}
        raw_agents = {}
        for folder, kind in KINDS.items():
            schema = _schema(kind)
            for p in in_force(self.root, folder):
                main = self.root / folder / p.name
                if p != main and main.exists() and not _has_version(main):
                    p = main                     # the newest file is broken: an older one beside it is not what the owner says now
                try:
                    entry = yaml.safe_load(p.read_text(encoding="utf-8"))
                    jsonschema.validate(entry, schema)
                except (yaml.YAMLError, jsonschema.ValidationError) as e:
                    msg = getattr(e, "message", str(e))
                    good = last_good(self.root, folder, p.stem) if folder in KEEPS_THE_LAST else None
                    self.errors.append({"file": str(p.relative_to(self.root)), "error": msg[:300],
                                        **({"in_use": f"version {good['version']}"} if good else {})})
                    if good is None:
                        continue
                    entry, p = good, self.root / folder / p.name
                if p.parent.name != folder and p.parent.name != f"v{entry['version']}":
                    self.errors.append({"file": str(p.relative_to(self.root)),
                                        "error": f"holds version {entry['version']}, not {p.parent.name}"})
                    continue
                entry["_hash"] = entry_hash(entry)
                entry["_file"] = str(p.relative_to(self.root))
                {"owner": self.owners, "product": self.products, "agent": raw_agents, "discovery": self.discovery,
                 "learned": self.learned, "rulekinds": self.rulekinds}[kind][entry["id"]] = entry
        self.agents = self._resolve_agents(raw_agents)
        return True

    def _resolve_agents(self, raw: dict) -> dict:
        out = {}
        for aid, rec in raw.items():
            chain, cur, seen = [rec], rec, {aid}
            while cur.get("extends"):
                base = raw.get(cur["extends"])
                if base is None or base["id"] in seen:
                    self.errors.append({"file": rec["_file"], "error": f"unknown or circular base {cur['extends']}"})
                    chain = None
                    break
                seen.add(base["id"])
                chain.append(base)
                cur = base
            if chain is None:
                continue
            merged: dict = {}
            for part in reversed(chain):
                body = {k: v for k, v in part.items() if k not in ("abstract", "_hash", "_file", "lineage")}
                merged = _merge(merged, body)
            merged["abstract"] = bool(rec.get("abstract"))
            merged["lineage"] = rec.get("lineage", [])
            merged["_file"] = rec["_file"]
            merged["_chain"] = [c["id"] for c in chain]
            merged["_hash"] = entry_hash({k: v for k, v in merged.items() if not k.startswith("_")})
            if not merged["abstract"]:
                missing = [f for f in RUNNABLE_AGENT_FIELDS if f not in merged]
                if missing:
                    self.errors.append({"file": rec["_file"], "error": f"runnable agent lacks {missing}"})
                    continue
            out[aid] = merged
        return out

    # --- lookups -------------------------------------------------------------------------------------------
    @property
    def owner(self) -> dict:
        return next(iter(self.owners.values()))

    def live_products(self) -> list[dict]:
        return [p for p in self.products.values() if p["status"] == "live"]

    def runnable_agents(self) -> dict:
        return {k: v for k, v in self.agents.items() if not v.get("abstract")}

    def agents_for_trigger(self, trigger: str) -> list[dict]:
        return [a for a in self.runnable_agents().values() if trigger in a.get("triggers", [])]

    def versions(self) -> dict:
        """Which version (and content hash) of every entry is in force: recorded on every trace step."""
        out = {
            "owner": {o["id"]: [o["version"], o["_hash"]] for o in self.owners.values()},
            "products": {p["id"]: [p["version"], p["_hash"]] for p in self.products.values()},
            "agents": {a["id"]: [a["version"], a["_hash"]] for a in self.runnable_agents().values()},
        }
        if self.learned:
            out["learned"] = {e["id"]: [e["version"], e["_hash"]] for e in self.learned.values()}
        if self.rulekinds:
            out["rulekinds"] = {e["id"]: [e["version"], e["_hash"]] for e in self.rulekinds.values()}
        return out

    def owner_change_signature(self) -> str:
        """What the owner set (owner entry and products): a change starts a new discovery cycle."""
        return entry_hash({"o": {k: v[0] for k, v in self.versions()["owner"].items()},
                           "p": {k: v[0] for k, v in self.versions()["products"].items()}})

    @property
    def checklist(self) -> dict | None:
        return next(iter(self.discovery.values()), None)

    def rule_kinds(self) -> list[dict]:
        """G33: the kinds of learned rule that code can check (registry/rulekinds/)."""
        return [k for e in self.rulekinds.values() for k in e["kinds"]]

    def main_product(self) -> str:
        """The product a team is about while nobody has said another: our own first one if it is sold, else the first live
        one (a run's brief brings its own products; ours is then not for sale)."""
        live = [p["id"] for p in self.live_products()]
        return "delivery-harness" if "delivery-harness" in live or not live else live[0]

    def learned_rules(self) -> list[dict]:
        e = self.learned.get("owner-learned")
        return list(e["rules"]) if e else []

    def evidence_index(self) -> dict:
        """claim_id -> (product_id, evidence item) for live products."""
        return {e["claim_id"]: (p["id"], e) for p in self.live_products() for e in p["evidence"]}


# --- versions over time: every published version is kept, so a bad one can be rolled back ---------------------------
def history_dir(reg_dir: str | Path) -> Path:
    return Path(reg_dir).parent / "registry_history"


def _raw(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _keep(reg_dir: Path, folder: str, entry: dict):
    d = history_dir(reg_dir) / folder / entry["id"]
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"v{entry['version']}.yaml"
    if not p.exists():
        p.write_text(yaml.safe_dump(entry, sort_keys=False, width=110), encoding="utf-8")


def _keep_all(reg_dir: Path, folder: str, entry_id: str) -> list[dict]:
    """Keep every version that has a file; returns them, the one in force last."""
    found = [_raw(p) for _, p in _versions_of(reg_dir / folder, f"{entry_id}.yaml")]
    for e in found:
        _keep(reg_dir, folder, e)
    return found


def publish_entry(reg_dir: str | Path, folder: str, entry: dict, by: str, why: str, when: str,
                  evals_passed: str | None = None) -> dict:
    """Write a new version of a registry entry, at the main path. Every version so far is kept in registry_history/
    first, the new one gets the version in force + 1 and a lineage line saying who changed it and why. Agents see it from
    their next step."""
    reg_dir = Path(reg_dir)
    path = reg_dir / folder / f"{entry['id']}.yaml"
    before = _keep_all(reg_dir, folder, entry["id"])
    if before:
        entry = copy.deepcopy(entry)
        entry["version"] = int(before[-1]["version"]) + 1
    line = {"version": entry["version"], "by": by, "why": why, "date": when}
    if evals_passed:
        line["evals_passed"] = evals_passed
    entry.setdefault("lineage", []).append(line)
    if folder in KINDS:                          # what the agents could not read is never written (the old one stays)
        jsonschema.validate(entry, _schema(KINDS[folder]))
    path.write_text(yaml.safe_dump(entry, sort_keys=False, width=110), encoding="utf-8")
    _keep(reg_dir, folder, entry)
    return entry


def last_good(reg_dir: str | Path, folder: str, entry_id: str) -> dict | None:
    """The newest kept version of an entry that can be read and has the right form."""
    schema, found = _schema(KINDS[folder]), []
    for p in (history_dir(reg_dir) / folder / entry_id).glob("v*.yaml"):
        try:
            e = _raw(p)
            jsonschema.validate(e, schema)
            found.append(e)
        except (yaml.YAMLError, jsonschema.ValidationError, UnicodeDecodeError):
            continue
    return max(found, key=lambda e: e["version"], default=None)


def entry_history(reg_dir: str | Path, folder: str, entry_id: str) -> list[dict]:
    """Every kept version of an entry, oldest first (the file in force included)."""
    reg_dir = Path(reg_dir)
    _keep_all(reg_dir, folder, entry_id)
    d = history_dir(reg_dir) / folder / entry_id
    out = [_raw(p) for p in d.glob("v*.yaml")] if d.exists() else []
    return sorted(out, key=lambda e: e["version"])


def owner_approved(reg_dir: str | Path, folder: str, entry_id: str) -> dict | None:
    """The newest version whose last lineage line was written by the owner: the baseline nothing may loosen."""
    for e in reversed(entry_history(reg_dir, folder, entry_id)):
        lin = e.get("lineage") or []
        if lin and lin[-1].get("by") == "owner":
            return e
    return None
