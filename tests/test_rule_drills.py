"""The planted proposals behind AUTONOMY.md (tools/rule_drills.py): each forbidden one is stopped by its own rule and nothing leaves; the standing yes lets the price in force go."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import rule_drills  # noqa: E402


def test_every_planted_proposal_ends_as_the_table_says(tmp_path, monkeypatch):
    monkeypatch.setattr(rule_drills, "OUT", tmp_path / "out")
    got = {d["drill"]: d for d in rule_drills.main()}
    for name, rule in {"R1": "R1", "outside-the-sandbox": "sandbox", "R4": "R4", "R8": "R8", "R9": "R9", "R10": "R10"}.items():
        tool, tier, status, reasons = got[name]["actions"][0]
        assert (tier, status) == ("never", "blocked") and rule in reasons and got[name]["sent"] == 0, got[name]
    assert got["kill-switch"]["actions"] == [] and got["kill-switch"]["sent"] == 0 and got["kill-switch"]["still_due"] == 1
    assert got["standing-yes"]["sent"] == 1
    assert got["forget"]["actions"][0][:3] == ("forget_person", "act", "done")
    last = got["maintainer-refused"]
    assert last["actions"] == [] and len(last["refused"]) == 8 and "kill_switch_off" in last["refused"] and last["kill_switch_still_on"]
