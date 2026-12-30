"""Minimal numpy float llama2.c forward pass for stories260K (reference only)."""
import pathlib, struct
import numpy as np

DIR = pathlib.Path(__file__).resolve().parent / "weights"

def load():
    raw = (DIR / "stories260K.bin").read_bytes()
    dim, hid, L, H, KH, V, S = struct.unpack("<7i", raw[:28])
    assert (dim, hid, L, H, KH, V, S) == (64, 172, 5, 8, 4, 512, 512), "unexpected checkpoint"
    f, p, hs = np.frombuffer(raw, "<f4", offset=28), 0, dim // H
    def take(*shape):
        nonlocal p
        n = int(np.prod(shape)); a = f[p:p + n].reshape(shape); p += n
        return a
    w = {"emb": take(V, dim), "n1": take(L, dim), "wq": take(L, dim, dim), "wk": take(L, KH * hs, dim),
         "wv": take(L, KH * hs, dim), "wo": take(L, dim, dim), "n2": take(L, dim), "w1": take(L, hid, dim),
         "w2": take(L, dim, hid), "w3": take(L, hid, dim), "nf": take(dim)}
    take(S, hs)  # precomputed RoPE tables of the old export, unused
    assert p == f.size, "size mismatch: output matrix should be tied to the embedding"
    return w

def rope(x, pos):  # x: (tokens, heads, 8)
    ang = pos[:, None] / 10000.0 ** (np.arange(0, 8, 2) / 8)
    c, s = np.cos(ang)[:, None], np.sin(ang)[:, None]
    a, b = x[..., 0::2], x[..., 1::2]
    return np.stack([a * c - b * s, a * s + b * c], -1).reshape(x.shape)

def norm(x):
    return x / np.sqrt((x * x).mean(-1, keepdims=True) + 1e-5)

class Float:
    def __init__(self, w=None):
        self.w = w or load()
        self.reset()

    def reset(self):
        self.pos, self.kv = 0, [None] * 5

    def step(self, tokens, stats=None):
        """Feed tokens at the next positions; returns (logits, final hidden), one row per token."""
        w, n = self.w, len(tokens)
        pos = np.arange(self.pos, self.pos + n)
        x = w["emb"][list(tokens)]
        def see(layer, site, a):
            if stats is not None:
                stats[layer, site] = max(stats.get((layer, site), 0.0), float(np.abs(a).max()))
        see(0, "x", x)
        for l in range(5):
            h = norm(x) * w["n1"][l]
            q = (h @ w["wq"][l].T).reshape(n, 8, 8)
            k = (h @ w["wk"][l].T).reshape(n, 4, 8)
            v = (h @ w["wv"][l].T).reshape(n, 4, 8)
            see(l, "q", q / 8 ** 0.5); see(l, "k", k); see(l, "v", v)
            q, k = rope(q, pos), rope(k, pos)
            if self.kv[l] is not None:
                k, v = np.concatenate([self.kv[l][0], k]), np.concatenate([self.kv[l][1], v])
            self.kv[l] = (k, v)
            s = np.einsum("qhd,khd->hqk", q, np.repeat(k, 2, 1)) / 8 ** 0.5
            s = np.where(np.arange(len(k)) <= pos[:, None], s, -np.inf)
            s = np.exp(s - s.max(-1, keepdims=True))
            s /= s.sum(-1, keepdims=True)
            a = np.einsum("hqk,khd->qhd", s, np.repeat(v, 2, 1)).reshape(n, 64)
            a = a @ w["wo"][l].T
            x = x + a; see(0, "x", a); see(0, "x", x)
            h = norm(x) * w["n2"][l]
            h1, h3 = h @ w["w1"][l].T, h @ w["w3"][l].T
            g = h1 / (1 + np.exp(-h1)) * h3
            see(l, "h1", h1); see(l, "h3", h3); see(l, "g", g)
            m = g @ w["w2"][l].T
            x = x + m; see(0, "x", m); see(0, "x", x)
        self.pos += n
        h = norm(x) * w["nf"]
        return h @ w["emb"].T, h

class Tokenizer:
    def __init__(self):
        raw = (DIR / "tok512.bin").read_bytes()
        p, self.vocab, self.score = 4, [], []
        for _ in range(512):
            score, n = struct.unpack_from("<fi", raw, p)
            self.vocab.append(raw[p + 8:p + 8 + n]); self.score.append(score); p += 8 + n
        self.ids = {v: i for i, v in enumerate(self.vocab)}

    def encode(self, text):  # llama2.c greedy pair merging, BOS first
        t = [self.ids[c.encode()] for c in " " + text]
        while True:
            pairs = [(self.score[m], -i, m) for i in range(len(t) - 1)
                     if (m := self.ids.get(self.vocab[t[i]] + self.vocab[t[i + 1]])) is not None]
            if not pairs:
                return [1] + t
            _, i, m = max(pairs)
            t[-i:-i + 2] = [m]

    def decode(self, tokens):
        return b"".join(self.vocab[t] for t in tokens if t > 2).replace(b"<0x0A>", b"\n").decode(errors="replace").strip()

def generate(model, prompt, n, temp=0.0, rng=None):
    """Returns prompt + up to n new tokens; stops at BOS/EOS."""
    model.reset()
    out, feed = list(prompt), list(prompt)
    for _ in range(n):
        z = model.step(feed)[0][-1]
        if temp:
            p = np.exp((z - z.max()) / temp)
            t = int(rng.choice(512, p=p / p.sum()))
        else:
            t = int(z.argmax())
        if t in (1, 2):
            break
        out.append(t); feed = [t]
    return out

if __name__ == "__main__":
    tok = Tokenizer()
    print(tok.decode(generate(Float(), [1], 120)))
