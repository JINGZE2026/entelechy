"""Tests for demo_repo. ``median_even`` and ``clamp_above`` are failing
on the shipped code (these are the FAIL_TO_PASS targets in the demo suite);
the rest must keep passing (PASS_TO_PASS regression checks)."""
from calc import clamp, median


def test_median_odd():
    assert median([3, 1, 2]) == 2


def test_median_even():
    assert median([1, 2, 3, 4]) == 2.5


def test_median_empty():
    assert median([]) == 0.0


def test_median_single():
    assert median([7]) == 7


def test_clamp_below():
    assert clamp(-5, 0, 10) == 0


def test_clamp_above():
    assert clamp(20, 0, 10) == 10


def test_clamp_inside():
    assert clamp(5, 0, 10) == 5


def test_clamp_boundary():
    assert clamp(10, 0, 10) == 10
