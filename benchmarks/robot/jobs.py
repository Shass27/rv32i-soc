"""Robot control tick: one job per seeded state."""
import numpy as np
from run import job
from robot import robot_int as R

PHASES = [("setup", 1, 2), ("scan", 2, 3), ("lookup", 3, 4), ("fk", 4, 5), ("policy", 5, 6), ("tick", 2, 6)]


def state(seed):
    """Arm near a point on a smooth trajectory, obstacle at d mm, scan with outliers."""
    rng = np.random.default_rng([seed, 11])
    brad = 65536 / (2 * np.pi)
    k = np.arange(256)[:, None] * 0.01
    way = rng.uniform(-1.4, 1.4, 6) + rng.uniform(0, 1, 6) * np.sin(
        2 * np.pi * rng.uniform(0.05, 0.4, 6) * k + rng.uniform(0, 2 * np.pi, 6))
    way = np.round(way * brad).astype(np.int32)
    times = (1000 + 10 * np.arange(256)).astype(np.int32)
    at = int(rng.integers(256))
    scan = rng.uniform(150, 1500) * (1 + 0.4 * np.linspace(-1, 1, 64) ** 2) + rng.normal(0, 10, 64)
    u = rng.random(64)
    scan = np.where(u < 0.04, rng.uniform(0, 60, 64), np.where(u > 0.95, rng.uniform(3500, 4095, 64), scan))
    q = way[at] + np.round(rng.uniform(-0.5, 0.5, 6) * brad).astype(np.int32)
    qd = np.round(rng.uniform(-1, 1, 6) * brad).astype(np.int32)
    return dict(scan=np.clip(np.round(scan), 0, 4095).astype(np.uint32), times=times, t=int(times[at]),
                q=q.astype(np.int32), qd=qd, waypoints=way)


def jobs(smoke=False, seeds=range(5)):
    p = R.load_policy()
    out = []
    for seed in seeds[:1] if smoke else seeds:
        st = state(seed)
        r = R.tick(st, p)
        t_now = st.pop("t")
        arrays = dict(st, sin_tab=p["sin_tab"], link_tab=p["link"], **{f"{n}{i}": p[f"{n}{i}"] for i in range(3) for n in "wb"})
        expect = dict(sorted=r["sorted"].astype(np.uint32), idx=np.int32([r["index"]]), T_end=r["chain"][5].astype(np.int32),
                      h1=r["layers"][0].astype(np.int32), h2=r["layers"][1].astype(np.int32), cmd=r["cmd"].astype(np.int32))
        defs = dict(T_NOW=t_now, **{f"SHIFT{i}": int(p["shift"][i]) for i in range(3)})
        out.append(job("robot", "tick", seed, "robot/tick.c", defs, arrays, expect, PHASES, smoke))
    return out
