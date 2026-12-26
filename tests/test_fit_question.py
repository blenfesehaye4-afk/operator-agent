"""One question per team about its fit, answered by a plain yes or no (practice week of 2026-12-24: the owner said yes to
fourteen such questions and nobody was written to)."""
import json

import pytest

from tests.test_delivery_and_fit import env, score  # noqa: F401  (env is a fixture)


def questions(op, pid, status="pending"):
    return op.s.q("SELECT id, args FROM approvals WHERE tool='hand_to_owner' AND prospect_id=? AND status=?", pid, status)


def give(op, pid, product, fit, step, **kw):
    return op._apply("research", step, 0, "score_prospect", {"prospect_id": pid, "product_id": product, "fit": fit,
                                                             "reasons": kw.get("reasons", []), "against": kw.get("against", [])}, None)


@pytest.mark.parametrize("decision, note, stage", [
    ("approved", "Fine, go ahead, within the brief.", "scored"), ("approved", "", "scored"),
    ("approved", "Seen. Do not write to them.", "unfit"), ("approved", "ok, park them", "unfit"), ("refused", "", "unfit")])
def test_a_plain_yes_or_no_answers_the_question(env, decision, note, stage):  # noqa: F811
    op = env["op"]
    score(op, "p01", 0.35)
    q = questions(op, "p01")
    assert len(q) == 1 and "May we write to this team?" in json.loads(q[0]["args"])["reason"]
    op.decide(q[0]["id"], decision, note)
    assert op.s.pipe("p01")["stage"] == stage
    assert op.s.first_tries("p01") == (1 if stage == "scored" else 0)          # a yes starts the first message by itself


def test_two_products_make_one_question_about_the_better_one(env):  # noqa: F811
    op = env["op"]
    give(op, "p01", "backlog-audit", 0.35, "s1")
    give(op, "p01", "delivery-harness", 0.5, "s2")
    q = questions(op, "p01")
    assert len(q) == 1 and json.loads(q[0]["args"])["product_id"] == "delivery-harness"
    give(op, "p02", "delivery-harness", 0.5, "s3")
    give(op, "p02", "backlog-audit", 0.35, "s4")
    assert json.loads(questions(op, "p02")[0]["args"])["product_id"] == "delivery-harness"
    assert op.s.pipe("p01")["product_id"] == op.s.pipe("p02")["product_id"] == "delivery-harness"


def test_unfit_for_one_product_does_not_close_the_team_for_another(env):  # noqa: F811
    op = env["op"]
    no = ["unfit: needs mobile apps, embedded or hardware work"]
    give(op, "p01", "backlog-audit", 0.1, "s1", against=no)
    give(op, "p01", "delivery-harness", 0.8, "s2", reasons=["fit: x"])
    give(op, "p02", "delivery-harness", 0.8, "s3", reasons=["fit: x"])
    give(op, "p02", "backlog-audit", 0.1, "s4", against=no)
    for pid in ("p01", "p02"):
        assert (op.s.pipe(pid)["stage"], op.s.pipe(pid)["product_id"]) == ("scored", "delivery-harness")


def test_a_clear_fit_for_the_other_product_takes_the_question_back(env):  # noqa: F811
    op = env["op"]
    give(op, "p01", "backlog-audit", 0.35, "s1")
    give(op, "p01", "delivery-harness", 0.8, "s2", reasons=["fit: x"])
    assert questions(op, "p01") == [] and len(questions(op, "p01", "cancelled")) == 1
    assert op.s.pipe("p01")["stage"] == "scored"
