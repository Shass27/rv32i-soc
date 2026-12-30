"""Fused SoC jobs that replay one pipeline run; every job's inputs are checked against earlier outputs."""
import pathlib
import sys
import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from run import job
import llm_int
import rag_int

QUERY, NEW = "The dog found a ball.", 8
STAGES = ["EMBED", "QKV", "ATT", "WO", "LIN", "GATE", "NORM", "CLS", "ARGMAX", "RETR", "HEAD"]
PHASES = {"EMBED": ["other1"], "QKV": ["other1", "matmul1", "other2"],
          "ATT": ["other1", "matmul1", "other2", "matmul2", "other3"], "WO": ["matmul1", "other1"],
          "LIN": ["matmul1", "other1"], "GATE": ["other1", "matmul1", "other2"], "NORM": ["other1"],
          "CLS": ["matmul1"], "ARGMAX": ["other1"],
          "RETR": ["matmul1", "other1", "matmul2", "other2", "sort", "other3", "setup", "search"],
          "HEAD": ["matmul1", "other1", "matmul2", "other2"]}

def same(a, b):
    assert np.array_equal(a, b), "job chain broken"

def i32(a):
    a = np.asarray(a)
    assert a.min() >= -2**31 and a.max() < 2**31
    return a.astype(np.int32)

def i16(a):
    assert np.abs(a).max() <= 32767
    return np.asarray(a).astype(np.int16)

class Trace:
    """Reads the model's operator trace in order."""
    def __init__(self, ops):
        self.ops, self.i = ops, 0

    def peek(self):
        return self.ops[self.i]["name"] if self.i < len(self.ops) else None

    def take(self, name):
        op = self.ops[self.i]
        assert op["name"] == name, (self.i, op["name"], name)
        self.i += 1
        return op["inputs"], op["output"]

    def linear(self):  # mm followed by requant
        a, acc = self.take("mm")
        r, out = self.take("requant")
        same(r["x"], acc)
        return a, r, out

def make(stage, name, layer, pos, n, defs, arrays, expect):  # app and seed are set by build()
    d = {f"S_{s}": i for i, s in enumerate(STAGES)}
    d.update(STAGE=STAGES.index(stage), **{k: f"({int(v)})" for k, v in defs.items()})
    names = PHASES[stage]
    phases = [(p, i + 1, i + 2) for i, p in enumerate(names)] + [("total", 1, len(names) + 1)]
    return job("llm", f"{name}_L{layer}_P{pos}_n{n}", 0, "llm/llm.c", d, arrays,
               {k: i32(v) for k, v in expect.items()}, phases)

def build(query=QUERY, new=NEW, app="llm", seed=0):
    model = llm_int.Int(trace=True)
    store = rag_int.Store(model)
    run = rag_int.pipeline(model, store, query, n=new)
    head, t, out = np.load(rag_int.HEAD), Trace(model.trace), []

    # retrieval
    pool, pooled = t.take("mm")
    r, y = t.take("rmsnorm"); same(r["x"], pooled)
    r, qv = t.take("requant"); same(r["x"], y)
    s, scores = t.take("mm"); same(s["b"], qv)
    so, ranked = t.take("sort")
    se, index = t.take("search")
    rows = ranked[::-1][:4] & 127
    same(rows, run["rows"]); same(se["key"], store.row_id[rows[0]])
    n_q = pool["b"].size
    out.append(make("RETR", "retrieval", -1, 0, n_q, {"NQ": n_q},
                    dict(eq=i32(pool["a"]), ones=i32(pool["b"]), vectors=i32(s["a"]), row_id=i32(store.row_id),
                         sorted_ids=i32(se["table"]), INVSQRT=i16(llm_int.INVSQRT)),
                    dict(qv=qv, scores=scores[:, 0], rows=rows, idx=[index])))

    # generation
    E = model.w["emb"][0]
    tokens, prompt = run["tokens"], store.docs[int(index)]
    same(tokens[:len(prompt)], prompt)
    kc = [np.zeros((4, 8, 0), np.int64) for _ in range(5)]
    vc = [np.zeros((4, 8, 0), np.int64) for _ in range(5)]
    groups = [tokens[i:i + 4][:len(prompt) - i] for i in range(0, len(prompt), 4)] + [[x] for x in tokens[len(prompt):-1]]
    pos, last_h, fed = 0, None, len(prompt)
    for step, group in enumerate(groups):
        n = len(group)
        r, x = t.take("requant"); same(r["x"], E[group].T)
        out.append(make("EMBED", "embed", -1, pos, n, {"NT": n, "SH": r["s"]}, dict(x=i32(r["x"])), dict(y=x)))
        for l in range(5):
            a, h = t.take("rmsnorm"); same(a["x"], x)
            (mq, rq_, q), (mk, rk, k), (mv, rv, v) = t.linear(), t.linear(), t.linear()
            for m in (mq, mk, mv):
                same(m["b"], h)
            ks = []
            for i in range(4):
                a, o = t.take("rope"); same(a["x"], k[8 * i:8 * i + 8]); ks.append(o)
            k, cos = np.concatenate(ks), i16(llm_int.COS[pos:pos + n])
            sin = i16(llm_int.SIN[pos:pos + n])
            out.append(make("QKV", "qkv", l, pos, n, {"NT": n, "SQ": rq_["s"], "SK": rk["s"], "SV": rv["s"]},
                            dict(x=i32(x), wq=i32(mq["a"]), wk=i32(mk["a"]), wv=i32(mv["a"]), COS=cos, SIN=sin,
                                 INVSQRT=i16(llm_int.INVSQRT)), dict(q=q, k=k, v=v)))
            kc[l] = np.concatenate([kc[l], k.reshape(4, 8, n)], 2)
            vc[l] = np.concatenate([vc[l], v.reshape(4, 8, n)], 2)
            keys, heads = pos + n, []
            for i in range(8):
                a, qh = t.take("rope"); same(a["x"], q[8 * i:8 * i + 8])
                m, sc = t.take("mm"); same(m["a"], qh.T); same(m["b"], kc[l][i // 2])
                soft, p = t.take("softmax"); same(soft["s"], sc)
                mix, o = t.take("mm"); same(mix["a"], vc[l][i // 2]); same(mix["b"], p.T)
                rr, o2 = t.take("requant"); same(rr["x"], o); heads.append(o2)
            heads = np.concatenate(heads)
            out.append(make("ATT", "att", l, pos, n, {"NT": n, "POS": pos, "KEYS": keys, "SH": soft["sh"]},
                            dict(q=i32(q), kc=i32(kc[l]), vc=i32(vc[l]), COS=cos, SIN=sin,
                                 EXP=i16(llm_int.EXP), RECIP=i16(llm_int.RECIP)), dict(heads=heads)))
            mo, ro, a_out = t.linear(); same(mo["b"], heads)
            ad, xo = t.take("add"); same(ad["a"], x); same(ad["b"], a_out)
            a, h = t.take("rmsnorm"); same(a["x"], xo)
            out.append(make("WO", "wo", l, pos, n, {"NT": n, "SH": ro["s"]},
                            dict(wo=i32(mo["a"]), heads=i32(heads), x=i32(x), INVSQRT=i16(llm_int.INVSQRT)),
                            dict(xo=xo, h=h)))
            x, hs = xo, []
            for name in ("w1", "w3"):
                m, rr, y = t.linear(); same(m["b"], h); hs.append(y)
                out.append(make("LIN", name, l, pos, n, {"NT": n, "SH": rr["s"]},
                                dict(w=i32(m["a"]), h=i32(h)), dict(y=y)))
            sm, g = t.take("silu_mul"); same(sm["a"], hs[0]); same(sm["b"], hs[1])
            m, rr, mo_ = t.linear(); same(m["b"], g)
            ad, xo = t.take("add"); same(ad["a"], x); same(ad["b"], mo_)
            out.append(make("GATE", "gate", l, pos, n, {"NT": n, "FA": sm["fa"], "S1": sm["s"], "S2": rr["s"]},
                            dict(h1=i32(hs[0]), h3=i32(hs[1]), w2=i32(m["a"]), x=i32(x), SILU=i16(llm_int.SILU_G)),
                            dict(xo=xo)))
            x = xo
        a, h = t.take("rmsnorm")
        wants_logits = t.peek() == "mm"
        assert wants_logits == (pos + n >= len(prompt))
        if wants_logits:
            xl, m_ = x[:, -1:], a["x"].shape[1]
            same(a["x"], xl)
            out.append(make("NORM", "norm", 5, pos, m_, {"NT": m_}, dict(x=i32(xl), INVSQRT=i16(llm_int.INVSQRT)),
                            dict(h=h)))
            z = []
            for c in range(4):
                m, part = t.take("mm"); same(m["b"], h); z.append(part)
                out.append(make("CLS", f"cls{c}", 5, pos, 1, {}, dict(w=i32(m["a"]), h=i32(h)), dict(z=part[:, 0])))
            z = np.concatenate(z)[:, 0]
            am, best = t.take("argmax"); same(am["x"], z)
            out.append(make("ARGMAX", "argmax", 5, pos, 1, {}, dict(z=i32(z)), dict(idx=[best])))
            assert int(best) == tokens[fed]
            fed, last_h = fed + 1, h[:, -1]
        pos += n
    assert fed == len(tokens) == len(prompt) + new

    # decision head
    m1, a1 = t.take("mm"); same(m1["b"][:, 0], last_h)
    re_, a2 = t.take("relu"); same(re_["x"], a1)
    m2, z = t.take("mm"); same(m2["b"], a2)
    am, act = t.take("argmax"); same(am["x"], z)
    assert t.peek() is None and int(act) == run["action"]
    out.append(make("HEAD", "head", 5, pos - 1, 1, {"S1": re_["s"]},
                    dict(w1=i32(head["w1"]), h=i32(last_h), w2=i32(head["w2"])), dict(z=z[:, 0], act=[act])))
    return [dict(j, app=app, seed=seed) for j in out], len(prompt)

def jobs(smoke=False):
    out, n_prompt = build()
    if smoke:  # layer 0 of the first prefill step and first decode step, the end of that step, retrieval and head
        decode = f"_P{n_prompt}_"
        keep = [j for j in out if j["case"].startswith(("retrieval", "head")) or
                (j["case"].startswith("embed") and ("_P0_" in j["case"] or decode in j["case"])) or
                ("_L0_" in j["case"] and ("_P0_" in j["case"] or decode in j["case"])) or
                ("_L5_" in j["case"] and decode in j["case"])]
        for j in keep:
            j["smoke"] = True
        return keep
    return out
