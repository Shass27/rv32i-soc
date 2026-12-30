"""Train the 23-56-56-6 policy MLP on the Apple GPU by imitating a PD + slowdown expert."""
import os
import time
import numpy as np
import robot_int as R

DT, TICKS, H = 0.01, 256, 56
WMAX = 127 / 256  # weight bound, gives 2^-8 int8 steps
BRAD = 65536 / (2 * np.pi)
N_TRAIN, N_VAL, N_TEST = 1600, 200, 200


def make_scan(rng, d):
    """64 readings (mm) around distance d[N], with noise and outliers."""
    n = len(d)
    ang = np.linspace(-1, 1, 64)
    scan = d[:, None] * (1 + 0.4 * ang**2) + rng.normal(0, 10, (n, 64))
    u = rng.random((n, 64))
    scan = np.where(u < 0.04, rng.uniform(0, 60, (n, 64)), scan)
    scan = np.where(u > 0.95, rng.uniform(3500, 4095, (n, 64)), scan)
    return np.clip(np.round(scan), 0, 4095).astype(np.int64)


def expert(err, qd, p10):
    """PD toward the waypoint, position term slowed near obstacles; command in [-1,1]."""
    slow = np.clip((p10 - 200) / 600, 0, 1)[:, None]
    return np.clip(4 * slow * err / BRAD - 2 * qd / BRAD, -1, 1)


def simulate(seed, n):
    """n closed-loop trajectories -> integer features [n,256,23] and expert commands [n,256,6]."""
    rng = np.random.default_rng(seed)
    t = np.arange(TICKS)[None, :, None] * DT
    mid, amp = rng.uniform(-1.4, 1.4, (n, 1, 6)), rng.uniform(0, 1, (n, 1, 6))
    f, ph = rng.uniform(0.05, 0.4, (n, 1, 6)), rng.uniform(0, 2 * np.pi, (n, 1, 6))
    way = np.round((mid + amp * np.sin(2 * np.pi * f * t + ph)) * BRAD).astype(np.int64)
    q = way[:, 0] / BRAD + rng.uniform(-0.6, 0.6, (n, 6))
    qd = rng.uniform(-0.6, 0.6, (n, 6))
    d0, d1 = rng.uniform(100, 1800, n), rng.uniform(100, 1800, n)
    X, Y = [], []
    for k in range(TICKS):
        qi, qdi = np.round(q * BRAD).astype(np.int64), np.round(qd * BRAD).astype(np.int64)
        qdi = R.sat16(qdi)
        _, med, p10 = R.scan_stats(make_scan(rng, d0 + (d1 - d0) * k / TICKS))
        err = way[:, k] - qi
        pos = R.fk(qi)[2]
        u = expert(err, qdi, p10)
        X.append(R.features(qi, qdi, err, pos, med, p10))
        Y.append(u)
        # exploration noise widens the visited states, labels stay clean
        qd = np.clip(qd + 4 * DT * np.clip(u + rng.normal(0, 0.3, u.shape), -1, 1), -2.5, 2.5)
        q = np.clip(q + DT * qd, -2.9, 2.9)
    return np.stack(X, 1).astype(np.int16), np.stack(Y, 1).astype(np.float32)


def splits():
    """Disjoint trajectories per split, one seed each."""
    return {k: (s, n) for k, s, n in (("train", 1, N_TRAIN), ("val", 2, N_VAL), ("test", 3, N_TEST))}


def quantize(Ws, bs, amax):
    """Power-of-two int8 weights; activation Q formats from training-set maxima."""
    fx = [12] + [min(14, int(np.floor(np.log2(32767 / m)))) for m in amax] + [14]
    out = {"shift": np.zeros(3, np.int32), "fmt": np.array(fx, np.int32), "wexp": np.zeros(3, np.int32)}
    for i, (W, b) in enumerate(zip(Ws, bs)):
        sw = int(np.floor(np.log2(127 / np.abs(W).max())))
        out[f"w{i}"] = np.round(W * 2.0**sw).astype(np.int32)
        out[f"b{i}"] = np.round(b * 2.0 ** (fx[i] + sw)).astype(np.int32)
        out["wexp"][i] = sw
        out["shift"][i] = fx[i] + sw - fx[i + 1]
        out[f"wf{i}"], out[f"bf{i}"] = W.astype(np.float32), b.astype(np.float32)
    return out


def main():
    import torch
    assert torch.backends.mps.is_available(), "Apple GPU (mps) required"
    dev = torch.device("mps")
    torch.manual_seed(0)
    print("device:", dev)
    data = {}
    for k in ("train", "val"):
        X, Y = simulate(*splits()[k])
        data[k] = (torch.tensor(X.reshape(-1, 23) / 4096, dtype=torch.float32, device=dev),
                   torch.tensor(Y.reshape(-1, 6), device=dev))
    X, Y = data["train"]
    nn = torch.nn
    net = nn.Sequential(nn.Linear(23, H), nn.ReLU(), nn.Linear(H, H), nn.ReLU(), nn.Linear(H, 6)).to(dev)
    epochs, bs = 150, 2048
    opt = torch.optim.AdamW(net.parameters(), lr=6e-3, weight_decay=0.01)
    sch = torch.optim.lr_scheduler.OneCycleLR(opt, 1e-2, total_steps=epochs * (len(X) // bs))
    t0 = time.time()
    for ep in range(epochs):
        perm = torch.randperm(len(X), device=dev)
        for i in range(len(X) // bs):
            j = perm[i * bs:(i + 1) * bs]
            loss = ((net(X[j]) - Y[j]) ** 2).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
            sch.step()
            with torch.no_grad():  # bounded weights keep the int8 step small
                for m in net[::2]:
                    m.weight.clamp_(-WMAX, WMAX)
        if ep % 25 == 24:
            with torch.no_grad():
                v = ((net(data["val"][0]).clamp(-1, 1) - data["val"][1]) ** 2).mean().sqrt()
            print(f"epoch {ep + 1} val rmse {v.item():.4f}")
    print(f"training time {time.time() - t0:.1f} s")
    with torch.no_grad():
        h1 = net[:2](X)
        amax = [h1.max().item(), net[2:4](h1).max().item()]
    lin = [net[0], net[2], net[4]]
    out = quantize([m.weight.detach().cpu().numpy() for m in lin],
                   [m.bias.detach().cpu().numpy() for m in lin], amax)
    print("weights:", sum(out[f"w{i}"].size for i in range(3)), "shifts:", out["shift"], "fmt:", out["fmt"])
    np.savez(os.path.join(R.HERE, "policy.npz"), sin_tab=R.SIN_TAB.astype(np.int32),
             link=R.LINK.astype(np.int32), **out)


if __name__ == "__main__":
    main()
