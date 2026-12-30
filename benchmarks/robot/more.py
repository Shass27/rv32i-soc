"""15 more arm states, for the spread."""
from robot import jobs as base


def jobs(smoke=False):
    return base.jobs(smoke, range(5, 20))
