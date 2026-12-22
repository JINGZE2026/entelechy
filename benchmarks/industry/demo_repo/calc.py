"""demo_repo — a tiny Python package used by the offline SWE-bench demo suite.

The two functions below deliberately contain bugs (see tests/test_calc.py).
Instances in ``demo/swe_demo.jsonl`` ask the agent to fix exactly these bugs;
the harness then runs the FAIL_TO_PASS tests against the agent's edits.
"""


def median(nums):
    """Return the median of a list of numbers.

    BUG: the even-length branch returns ``nums[mid]`` instead of the
    average of the two middle elements.
    """
    nums = sorted(nums)
    n = len(nums)
    if n == 0:
        return 0.0
    mid = n // 2
    if n % 2 == 0:
        return nums[mid]  # should be (nums[mid - 1] + nums[mid]) / 2
    return nums[mid]


def clamp(value, lo, hi):
    """Clamp ``value`` into ``[lo, hi]``.

    BUG: the upper-bound branch returns ``lo`` instead of ``hi``.
    """
    if value < lo:
        return lo
    if value > hi:
        return lo  # should be: return hi
    return value
