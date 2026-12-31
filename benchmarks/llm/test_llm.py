"""Plain asserts, fixed seeds: python test_llm.py"""
import numpy as np
import float_ref
import llm_int
import rag_int
import train_head

def size(v):
    return np.size(v) * 4

def test_primitives():
    assert llm_int.requant(np.array([3, -3, 1 << 20, -(1 << 20)]), 1).tolist() == [2, -1, 32767, -32768]
    assert llm_int.requant(np.array([20000, -20000]), 0, 16383).tolist() == [16383, -16383]
    keys = np.array([2**32 - 1, 0, 2**31])
    assert rag_int.sort(keys).tolist() == [0, 2**31, 2**32 - 1]
    assert rag_int.search(np.array([-5, 0, 9]), -5) == 0 and rag_int.search(np.array([-5, 0, 9]), 1) == -1
    try:
        llm_int.mm(np.full((1, 4), 32767), np.full((4, 1), 32767))
        raise RuntimeError("overflow not caught")
    except AssertionError:
        pass

def test_formats():
    assert llm_int.calibrate() == (llm_int.FRAC, llm_int.XF)

def test_batching_and_length():
    ids = float_ref.generate(float_ref.Float(), [1], 255, 0.9, np.random.default_rng(5))
    ids = (ids * 4)[:llm_int.MAX_SEQ]
    a, b = llm_int.Int(), llm_int.Int()
    za, ha = a.forward(ids)
    one = [b.step([t]) for t in ids]
    assert np.array_equal(za, np.concatenate([o[0] for o in one]))
    assert np.array_equal(ha, np.concatenate([o[1] for o in one]))

def test_trace_replay():
    model = llm_int.Int(trace=True)
    store = rag_int.Store(model)
    rag_int.pipeline(model, store, "The dog found a ball.", n=8)
    for job in model.trace:
        out = llm_int.OPS[job["name"]](**job["inputs"])
        assert np.array_equal(out, job["output"]), job["name"]
        bytes_ = sum(map(size, job["inputs"].values())) + size(job["output"])
        assert bytes_ <= 56 * 1024, (job["name"], job["layer"], bytes_)
    assert {j["name"] for j in model.trace} == set(llm_int.OPS)

def test_retrieval():
    model = llm_int.Int()
    store = rag_int.Store(model)
    hits = sum(rag_int.retrieve(model, store, store.tok.encode(t))[0][0] == i for i, t in enumerate(rag_int.SNIPPETS))
    print("  snippet as query retrieves itself: %d/128" % hits)
    assert hits >= 120

def test_agreement():
    rate, n = llm_int.agreement()
    print("  int/float next-token agreement %.4f over %d positions" % (rate, n))
    assert n >= 500 and rate >= 0.8

def test_head():
    train_head.PER_CLASS = 20
    X, y, _, _ = train_head.dataset(seed=99)
    acc = (train_head.predict(np.load(rag_int.HEAD), X) == y).mean()
    print("  head accuracy on fresh stories %.3f" % acc)
    assert acc > 0.4

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
