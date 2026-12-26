"""24 Dec 2026, first blind practice week: the proofs of two products had the same names, so a true price answer about one product was
checked against the other product's proof and refused."""
import shutil

from operator_endpoint import brief
from opagent.registry import Registry

from .test_unknown_world import BRIEF, REGISTRY, form


def test_two_products_never_share_the_name_of_a_proof(tmp_path):
    f, _ = brief.check(form(), BRIEF)
    one = f["products"][0]
    f["products"].append({**one, "id": "shop-audit", "name": "Shop audit", "evidence": [{"claim": "We found 9 problems.", "quote": "x", "measured": ""}]})
    f["products"].append({**one, "id": "Shop Audit", "name": "Third", "evidence": []})
    f["products"].append({**one, "id": "fourth", "name": "Fourth", "evidence": []})
    reg_dir = tmp_path / "registry"
    shutil.copytree(REGISTRY, reg_dir)
    reg = Registry(reg_dir)
    reg.reload(force=True)
    brief.publish(reg_dir, reg, f, 0.0)
    reg = Registry(reg_dir)
    reg.reload(force=True)
    mine = reg.live_products()
    names = [e["claim_id"] for p in mine for e in p["evidence"]]
    assert len(mine) == 4 and len(names) == len(set(names))
    assert all(reg.evidence_index()[e["claim_id"]][1]["claim"] == e["claim"] for p in mine for e in p["evidence"])
