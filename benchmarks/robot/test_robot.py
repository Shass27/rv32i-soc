"""Checks for the integer robot tick: python test_robot.py"""
import numpy as np
import robot_int as R
import train_policy as T


def float_fk(q):
    """Double-precision DH chain, position in mm."""
    M = np.broadcast_to(np.eye(4), (len(q), 4, 4))
    for j in range(6):
        th, al = q[:, j] / T.BRAD, np.radians(R.DH_ALPHA[j])
        c, s, ca, sa = np.cos(th), np.sin(th), np.cos(al), np.sin(al)
        A = np.zeros((len(q), 4, 4))
        A[:, 0] = np.stack([c, -s * ca, s * sa, R.DH_A[j] * c], 1)
        A[:, 1] = np.stack([s, c * ca, -c * sa, R.DH_A[j] * s], 1)
        A[:, 2] = [0, sa, ca, R.DH_D[j]]
        A[:, 3, 3] = 1
        M = M @ A
    return M[:, :3, 3]


def test_fk():
    q = np.random.default_rng(10).integers(-32768, 32768, (20000, 6))
    e = np.linalg.norm(R.fk(q)[2] / 16 - float_fk(q), axis=1)
    print(f"FK error mm: mean {e.mean():.3f} max {e.max():.3f}")
    assert e.max() < 5


def test_policy():
    p = R.load_policy()
    X, Y = T.simulate(*T.splits()["test"])
    X, Y = X.reshape(-1, 23).astype(np.int64), Y.reshape(-1, 6)
    yi = np.concatenate([R.policy(X[i:i + 4096], p)[1] for i in range(0, len(X), 4096)]) / 16384
    a = X / 4096
    for i in range(3):
        a = a @ p[f"wf{i}"].T + p[f"bf{i}"]
        a = np.maximum(a, 0) if i < 2 else np.clip(a, -1, 1)
    for name, d in (("float-expert", a - Y), ("int-expert", yi - Y), ("int-float", yi - a)):
        print(f"held-out {name}: rmse {np.sqrt((d**2).mean()):.4f} mae {np.abs(d).mean():.4f} max {np.abs(d).max():.3f}")
    print(f"expert rms (scale): {np.sqrt((Y**2).mean()):.4f}")
    assert np.sqrt(((yi - Y) ** 2).mean()) < np.sqrt((Y**2).mean())


def random_state(seed):
    rng = np.random.default_rng(seed)
    times = 1000 + 10 * np.arange(256, dtype=np.int32)
    return dict(scan=T.make_scan(rng, rng.uniform(100, 1800, 1))[0], times=times,
                t=int(times[rng.integers(256)]), q=rng.integers(-27000, 27001, 6),
                qd=rng.integers(-26000, 26001, 6), waypoints=rng.integers(-27000, 27001, (256, 6)))


def test_ticks():
    p = R.load_policy()
    assert np.array_equal(p["sin_tab"], R.SIN_TAB) and np.array_equal(p["link"], R.LINK)
    for seed in range(20):
        st = random_state(seed)
        out = R.tick(st, p)  # mm and requant assert int32 range
        assert out["found"] >= 0 and st["times"][out["index"]] == st["t"]
        assert np.all(np.diff(out["sorted"]) >= 0) and np.abs(out["cmd"]).max() <= 16384
    st["t"] += 1
    miss = R.tick(st, p)
    assert miss["found"] == -1 and miss["index"] == 255


if __name__ == "__main__":
    test_fk()
    test_policy()
    test_ticks()
    print("PASS")
