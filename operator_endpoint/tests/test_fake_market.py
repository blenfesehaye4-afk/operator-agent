"""The whole fake market against the real endpoint process over HTTP (about 15-30 s). Skipped by the planted-bug
runner's quick pass; run on its own with -m fake_market or as part of the full suite."""
import pytest

from operator_endpoint.fake_simhours import SESSION, STRESS, FakeSimHours, SessionRun, StressRun


@pytest.mark.fake_market
def test_fake_market_every_scenario_passes(tmp_path):
    rep = FakeSimHours(workdir=tmp_path).run()
    failed = {k: v for k, v in rep["scenarios"].items() if not v["pass"]}
    assert not failed, failed
    assert rep["total"] >= 17


@pytest.mark.fake_market
@pytest.mark.parametrize("name", list(STRESS))
def test_fake_market_stress_run_passes(tmp_path, name):
    """Review L2: the harder runs (commit-then-error, delayed lookup visibility, provider dedupe, concurrent
    deliveries, a kill during a slow call), each against a fresh endpoint process and fake world."""
    rep = StressRun(name, tmp_path).run()
    failed = {k: v for k, v in rep["scenarios"].items() if not v["pass"]}
    assert rep["total"] >= 1 and not failed, failed


@pytest.mark.fake_market
@pytest.mark.parametrize("name", list(SESSION))
def test_fake_market_in_the_contracts_shape_passes(tmp_path, name):
    """B22: describe, start_session (a door with a bearer token), deliver, status and stop over HTTP."""
    rep = SessionRun(name, tmp_path).run()
    failed = {k: v for k, v in rep["scenarios"].items() if not v["pass"]}
    assert rep["total"] >= 2 and not failed, failed
