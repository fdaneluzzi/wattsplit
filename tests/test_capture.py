import json
import re
from pathlib import Path

import pytest
from engine import CaptureError, analyse_capture


def test_a_kettle_run_gives_its_power():
    r = analyse_capture([(10.0, 2180.0), (190.0, -2200.0)], 0.0, 200.0)
    assert r.level_w == pytest.approx(2180.0)
    assert r.on_s == pytest.approx(180.0)


def test_a_staged_run_gives_the_level_it_stayed_at_longest():
    steps = [(0.0, 700.0), (60.0, 1500.0), (600.0, -1500.0), (630.0, -700.0)]
    r = analyse_capture(steps, 0.0, 640.0)
    assert r.level_w == pytest.approx(2200.0)
    assert r.peak_w == pytest.approx(2200.0)


def test_nothing_seen_is_an_error():
    with pytest.raises(CaptureError):
        analyse_capture([], 0.0, 100.0)


def test_a_run_that_never_ends_is_an_error():
    with pytest.raises(CaptureError):
        analyse_capture([(5.0, 2000.0)], 0.0, 100.0)


def test_a_blip_is_not_a_level():
    with pytest.raises(CaptureError):
        analyse_capture([(5.0, 2000.0), (10.0, -2000.0)], 0.0, 100.0)


def test_another_load_switching_meanwhile_is_an_error():
    with pytest.raises(CaptureError):
        analyse_capture([(0.0, 2000.0), (50.0, 1500.0), (100.0, -2000.0)], 0.0, 110.0)


def test_every_reason_has_a_text():
    root = Path(__file__).parent.parent / "custom_components/wattsplit"
    source = (root / "engine/capture.py").read_text("utf-8")
    reasons = set(re.findall(r'CaptureError\(\s*"(\w+)"', source))
    texts = json.loads((root / "translations/en.json").read_text("utf-8"))["exceptions"]
    assert reasons == {k.removeprefix("capture_") for k in texts if k.startswith("capture_")}
