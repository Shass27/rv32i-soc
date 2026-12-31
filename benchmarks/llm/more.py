"""Extra pipeline runs: two more prompts, and one long generation to see the cost grow with context."""
from llm.jobs import build


def jobs(smoke=False):
    runs = [dict(query="Lily was sad.", seed=1), dict(query="a car", seed=2), dict(new=40, app="llm40")]
    return [j for r in runs for j in build(**r)[0]]
