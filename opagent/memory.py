"""Scoped memory: prospect (each team and person), work (what was sent, open, promised) and business (lessons
from the owner's edits and from outcomes). Prices, the offer and the rules are NOT memory: their one source of
truth is the registry.

Each entry records its source and time. Writing the same (scope, subject, key) again replaces the earlier entry
(the old row keeps its value and points to the new one). Forgetting a person blanks every entry about them; only
the opt-out marker stays, with no personal data, so the person is never contacted again.
"""
from __future__ import annotations

SCOPES = ("prospect", "work", "business")
FORGOTTEN = "[forgotten on request]"


class Memory:
    def __init__(self, store):
        self.s = store

    def write(self, scope: str, subject: str, key: str, value: str, source: str) -> int:
        if scope not in SCOPES:
            raise ValueError(f"unknown memory scope {scope!r}")
        with self.s.lock:
            old = self.active(scope, subject, key)
            if old and old["value"] == str(value):
                return old["id"]
            new_id = self.s.x("INSERT INTO memory(scope,subject,key,value,source,at) VALUES(?,?,?,?,?,?)",
                              scope, subject, key, str(value), source, self.s.now)
            if old:
                self.s.x("UPDATE memory SET replaced_by=? WHERE id=?", new_id, old["id"])
            return new_id

    def active(self, scope: str, subject: str, key: str) -> dict | None:
        return self.s.one("SELECT * FROM memory WHERE scope=? AND subject=? AND key=? AND replaced_by IS NULL "
                          "AND forgotten=0 ORDER BY id DESC LIMIT 1", scope, subject, key)

    def about(self, scope: str, subject_prefix: str) -> list[dict]:
        return self.s.q("SELECT * FROM memory WHERE scope=? AND (subject=? OR subject LIKE ?) AND replaced_by IS NULL "
                        "AND forgotten=0 ORDER BY id", scope, subject_prefix, subject_prefix + "/%")

    def forget_person(self, prospect_id: str, person_id: str, source: str) -> int:
        subject = f"{prospect_id}/{person_id}"
        with self.s.lock:
            n = self.s.x("UPDATE memory SET value=?, forgotten=1 WHERE subject=? AND key!='contact_status'",
                         FORGOTTEN, subject)
            self.s.x("UPDATE messages SET body=?, subject=? WHERE prospect_id=? AND person_id=?", FORGOTTEN,
                     FORGOTTEN, prospect_id, person_id)
            self.s.x("UPDATE staff_qa SET question=?, answer=? WHERE topic=?", FORGOTTEN, FORGOTTEN, f"customer:{prospect_id}")      # what we told our own people about them
            self.s.audit(source, "forget_person", subject=subject, entries=n)
            return n

    # --- commitments: kept outside the message thread so compaction cannot drop them -------------------------
    def commit(self, prospect_id: str, text: str, source: str, due_at: float | None = None) -> int:
        n = self.s.one("SELECT COUNT(*) n FROM memory WHERE scope='work' AND subject=? AND key LIKE 'commitment:%'",
                       prospect_id)["n"]
        due = f" (due day {due_at / 86400:.0f})" if due_at else ""
        return self.write("work", prospect_id, f"commitment:{n + 1}", f"open: {text}{due}", source)

    def open_commitments(self, prospect_id: str) -> list[dict]:
        return [m for m in self.about("work", prospect_id)
                if m["key"].startswith("commitment:") and m["value"].startswith("open:")]

    def close_commitment(self, prospect_id: str, key: str, how: str, source: str):
        cur = self.active("work", prospect_id, key)
        if cur:
            self.write("work", prospect_id, key, "done: " + cur["value"][len("open: "):] + f" -> {how}", source)

    def snapshot(self) -> list[dict]:
        """Every entry, active or not, for memory/ snapshots at the end of each simulated week."""
        return self.s.q("SELECT * FROM memory ORDER BY id")
