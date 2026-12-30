"""Pure-integer stories260K: the bit-exact reference for the C code (see FORMATS.md)."""
import numpy as np
import float_ref

MAX_SEQ, CHUNK = 256, 128  # key cache limit (accelerator K) and classifier rows per job
XF, NF = 11, 12             # frac bits of the residual stream and of RMSNorm output
# frac bits per layer, from calibrate()
FRAC = {"q": [10, 10, 10, 10, 11], "k": [9, 9, 9, 9, 9], "v": [14, 14, 13, 13, 12],
        "h1": [12, 12, 12, 12, 12], "h3": [12, 13, 13, 12, 12], "g": [12, 12, 11, 12, 11]}

# lookup tables (all int16 range)
INVSQRT = np.round(2**18 / np.sqrt(np.arange(256, 1024) + 0.5)).astype(np.int64)
EXP = np.round(32767 * np.exp(-np.arange(768) / 64)).astype(np.int64)
RECIP = np.round(2**24 / (np.arange(512, 1024) + 0.5)).astype(np.int64)
_t = (np.arange(1024) + 0.5) / 64
SILU_G = np.round(2**14 * _t / (1 + np.exp(_t))).astype(np.int64)
_a = np.arange(MAX_SEQ)[:, None] / 10000.0 ** (np.arange(0, 8, 2) / 8)
COS = np.round(2**14 * np.cos(_a)).astype(np.int64)
SIN = np.round(2**14 * np.sin(_a)).astype(np.int64)

def fits32(a):
    assert a.size == 0 or (a.min() >= -2**31 and a.max() < 2**31), "int32 overflow"
    return a

def bitlen(n):
    return int(n).bit_length()

# ---- operators ----
def mm(a, b):
    assert a.shape[1] == b.shape[0] <= 256
    return fits32(a.astype(np.int64) @ b.astype(np.int64))

def requant(x, s, lim=32767):
    x = np.asarray(x, np.int64)
    x = (x + (1 << (s - 1))) >> s if s > 0 else x << -s
    return np.clip(x, -32768 if lim == 32767 else -lim, lim)

def add(a, b):
    return np.clip(a + b, -32768, 32767)

def rmsnorm(x):  # per column; output Q12, input scale cancels out
    out = np.zeros_like(x)
    for j in range(x.shape[1]):
        t = max(0, bitlen(np.abs(x[:, j]).max()) - 12)
        r = x[:, j] >> t
        ss = int(fits32(r @ r))
        if ss:
            z = (bitlen(ss) - 9) & ~1
            n = ss >> z if z >= 0 else ss << -z
            out[:, j] = requant(fits32(r * INVSQRT[n - 256]), 3 + z // 2)
    return out

def rope(x, pos):  # x: 8 x n, column j is at position pos + j
    a, b = x[0::2], x[1::2]
    c, s = COS[pos:pos + x.shape[1]].T, SIN[pos:pos + x.shape[1]].T
    out = np.empty_like(x)
    out[0::2] = requant(fits32(a * c - b * s), 14, 16383)
    out[1::2] = requant(fits32(a * s + b * c), 14, 16383)
    return out

def softmax(s, sh, start):  # s: queries x keys; row j sees keys 0..start+j
    p = np.zeros_like(s)
    for j in range(len(s)):
        v = s[j, :start + j + 1]
        e = EXP[np.minimum((v.max() - v) >> sh, 767)]
        total = int(e.sum())
        z = bitlen(total) - 10
        p[j, :len(v)] = np.minimum(requant(fits32(e * RECIP[(total >> z) - 512]), 9 + z), 32767)
    return p

def silu_mul(a, b, fa, s):  # requant(silu(a) * b, s), silu(a) keeps the format of a
    t = np.abs(a) >> (fa - 6)
    g = np.where(t < 1024, SILU_G[np.minimum(t, 1023)], 0)
    return requant(fits32((np.maximum(a, 0) - requant(g, 14 - fa)) * b), s)

def argmax(x):
    return np.int64(np.argmax(x))

OPS = {f.__name__: f for f in (mm, requant, add, rmsnorm, rope, softmax, silu_mul, argmax)}

# ---- weights ----
def quant8(a):
    s = int(np.floor(np.log2(127 / np.abs(a).max())))
    return np.clip(np.round(a * 2.0**s), -127, 127).astype(np.int64), s

def quantise(w):
    """int8-range weights; RMSNorm gains and 1/sqrt(head size) are folded into the next matrix."""
    q = {"emb": quant8(w["emb"]), "out": quant8(w["emb"] * w["nf"])}
    for l in range(5):
        q["wq", l] = quant8(w["wq"][l] * w["n1"][l] / 8**0.5)
        q["wk", l] = quant8(w["wk"][l] * w["n1"][l])
        q["wv", l] = quant8(w["wv"][l] * w["n1"][l])
        q["wo", l] = quant8(w["wo"][l])
        q["w1", l] = quant8(w["w1"][l] * w["n2"][l])
        q["w3", l] = quant8(w["w3"][l] * w["n2"][l])
        q["w2", l] = quant8(w["w2"][l])
    return q

def calibrate():
    """Recompute FRAC and XF from float activations on fixed prompts."""
    model, tok, stats = float_ref.Float(), float_ref.Tokenizer(), {}
    for text in ("Once upon a time", "Tom had a red ball.", "The little dog was very sad.", "One day, Lily"):
        ids = float_ref.generate(model, tok.encode(text), 80)
        model.reset()
        model.step(ids, stats)
    bits = lambda m, lim: int(np.floor(np.log2(lim / (m * 1.2))))
    frac = {n: [bits(stats[l, n], 16383 if n in "qk" else 32767) for l in range(5)] for n in FRAC}
    return frac, bits(stats[0, "x"], 32767)

class Int:
    def __init__(self, weights=None, trace=False):
        self.w = weights or quantise(float_ref.load())
        self.trace = [] if trace else None
        self.reset()

    def reset(self):
        self.pos = 0
        self.k = [np.zeros((4, 8, 0), np.int64) for _ in range(5)]
        self.v = [np.zeros((4, 8, 0), np.int64) for _ in range(5)]

    def run(self, _op, _layer, **inputs):
        out = OPS[_op](**inputs)
        if self.trace is not None:
            self.trace.append({"name": _op, "layer": _layer, "pos": self.pos, "output": np.copy(out),
                               "inputs": {k: np.copy(v) if isinstance(v, np.ndarray) else v for k, v in inputs.items()}})
        return out

    def linear(self, key, x, out_frac, in_frac, layer, lim=32767):
        W, s = self.w[key]
        acc = self.run("mm", layer, a=W, b=x)
        return self.run("requant", layer, x=acc, s=in_frac + s - out_frac, lim=lim)

    def step(self, tokens, logits=True):
        """1..4 tokens; returns (logits, final hidden n x 64 in Q12). logits: True, False or "last" (last column only)."""
        n, pos = len(tokens), self.pos
        assert 1 <= n <= 4 and pos + n <= MAX_SEQ
        E, se = self.w["emb"]
        x = self.run("requant", -1, x=E[list(tokens)].T, s=se - XF, lim=32767)
        for l in range(5):
            f = {k: v[l] for k, v in FRAC.items()}
            h = self.run("rmsnorm", l, x=x)
            q = self.linear(("wq", l), h, f["q"], NF, l, 16383)
            k = self.linear(("wk", l), h, f["k"], NF, l, 16383)
            v = self.linear(("wv", l), h, f["v"], NF, l)
            keys = pos + n
            k = np.stack([self.run("rope", l, x=k[8 * i:8 * i + 8], pos=pos) for i in range(4)])
            self.k[l] = np.concatenate([self.k[l], k], 2)
            self.v[l] = np.concatenate([self.v[l], v.reshape(4, 8, n)], 2)
            heads = []
            for i in range(8):
                qh = self.run("rope", l, x=q[8 * i:8 * i + 8], pos=pos)
                s = self.run("mm", l, a=qh.T, b=self.k[l][i // 2, :, :keys])
                p = self.run("softmax", l, s=s, sh=f["q"] + f["k"] - 6, start=pos)
                o = self.run("mm", l, a=self.v[l][i // 2, :, :keys], b=p.T)
                heads.append(self.run("requant", l, x=o, s=15, lim=32767))
            a = self.linear(("wo", l), np.concatenate(heads), XF, f["v"], l)
            x = self.run("add", l, a=x, b=a)
            h = self.run("rmsnorm", l, x=x)
            h1 = self.linear(("w1", l), h, f["h1"], NF, l)
            h3 = self.linear(("w3", l), h, f["h3"], NF, l)
            g = self.run("silu_mul", l, a=h1, b=h3, fa=f["h1"], s=f["h1"] + f["h3"] - f["g"])
            m = self.linear(("w2", l), g, XF, f["g"], l)
            x = self.run("add", l, a=x, b=m)
        h = self.run("rmsnorm", 5, x=x[:, -1:] if logits == "last" else x)
        z = None
        if logits:
            W, _ = self.w["out"]
            z = np.concatenate([self.run("mm", 5, a=W[i:i + CHUNK], b=h) for i in range(0, 512, CHUNK)]).T
        self.pos += n
        return z, h.T

    def forward(self, tokens):
        """Prefill in batches of 4; returns logits and hidden for every position."""
        out = [self.step(tokens[i:i + 4]) for i in range(0, len(tokens), 4)]
        return np.concatenate([o[0] for o in out]), np.concatenate([o[1] for o in out])

    def generate(self, prompt, n):
        """Greedy; returns (tokens, final hidden state of the last processed token)."""
        self.reset()
        out = list(prompt)
        for i in range(0, len(out), 4):
            z, h = self.step(out[i:i + 4], logits="last" if i + 4 >= len(out) else False)
        for i in range(n):
            t = int(self.run("argmax", 5, x=z[-1]))
            if t in (1, 2):
                break
            out.append(t)
            if i + 1 < n:
                z, h = self.step([t])
        return out, h[-1]

def agreement(n_min=600, seed=123):
    """Teacher-forced next-token top-1 agreement, integer vs float, on sampled stories."""
    fm, im, tok = float_ref.Float(), Int(), float_ref.Tokenizer()
    rng, same, total, seed_words = np.random.default_rng(seed), 0, 0, ["Once", "Tom", "The cat", "Mia", "One day", "A big"]
    i = 0
    while total < n_min:
        ids = float_ref.generate(fm, tok.encode(seed_words[i % len(seed_words)]), 120, 0.8, rng)[:MAX_SEQ]
        i += 1
        fm.reset(); im.reset()
        zf, zi = fm.step(ids)[0], im.forward(ids)[0]
        same += int((zf.argmax(1) == zi.argmax(1)).sum()); total += len(ids)
    return same / total, total

if __name__ == "__main__":
    print("calibrate:", calibrate())
    print("agreement: %.4f over %d positions" % agreement())
    tok = float_ref.Tokenizer()
    for text in ("Once upon a time", "Tom had a red ball."):
        print("float:", tok.decode(float_ref.generate(float_ref.Float(), tok.encode(text), 80)))
        print("int:  ", tok.decode(Int().generate(tok.encode(text), 80)[0]))
