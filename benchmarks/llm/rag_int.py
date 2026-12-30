"""Pipeline 1: query -> scores -> top-k by sorting -> ID search -> generate -> decision head."""
import pathlib
import numpy as np
import float_ref
import llm_int
from llm_int import mm, requant

HEAD = pathlib.Path(__file__).resolve().parent / "head.npz"
BIAS, TOPK, NEW_TOKENS = 1 << 23, 4, 40  # score offset makes keys unsigned
ACTIONS = ["girl", "boy", "animal", "thing"]

def sort(keys):  # accelerator model: unsigned 32-bit ascending
    assert keys.min() >= 0 and keys.max() < 2**32
    return np.sort(keys)

def search(table, key):  # accelerator model: signed sorted table, exact match -> index, else -1
    i = int(np.searchsorted(table, key))
    return np.int64(i if i < len(table) and table[i] == key else -1)

def relu(x, s):
    return np.maximum(requant(x, s), 0)

llm_int.OPS.update(sort=sort, search=search, relu=relu)

SUBJECTS = ["The little girl", "The little boy", "Lily", "Tom", "The dog", "The cat", "The bird", "The bunny",
            "The big bear", "The fish", "Mom", "Dad", "The red car", "The old tree", "The frog", "Tim"]
ACTS = ["liked to play in the park.", "found a big red ball.", "was very sad.", "wanted to eat an apple.",
        "went to the beach.", "made a new friend.", "could not find the toy.", "was happy at home."]
SNIPPETS = [f"{s} {a}" for s in SUBJECTS for a in ACTS]

def embed_text(model, tokens):
    """Sum-pooled token embeddings, RMS-normalised, int8 (64 x 1)."""
    E, _ = model.w["emb"]
    pooled = model.run("mm", -1, a=E[list(tokens)].T, b=np.ones((len(tokens), 1), np.int64))
    y = model.run("rmsnorm", -1, x=pooled)
    return model.run("requant", -1, x=y, s=8, lim=127)

class Store:
    def __init__(self, model):
        self.tok = float_ref.Tokenizer()
        docs = [self.tok.encode(t) for t in SNIPPETS]
        self.vectors = np.concatenate([embed_text(llm_int.Int(model.w), d) for d in docs], 1).T  # 128 x 64
        self.row_id = np.random.default_rng(7).choice(2**32, len(docs), replace=False) - 2**31  # ID of each row
        order = np.argsort(self.row_id)
        self.sorted_ids, self.docs = self.row_id[order], [docs[i] for i in order]

def retrieve(model, store, query_tokens):
    """Returns (top-k rows, index of the best document in the sorted ID table)."""
    scores = model.run("mm", -1, a=store.vectors, b=embed_text(model, query_tokens))[:, 0]
    keys = ((scores + BIAS) << 7) | np.arange(len(scores))
    ranked = model.run("sort", -1, keys=keys)
    rows = ranked[::-1][:TOPK] & 127
    index = model.run("search", -1, table=store.sorted_ids, key=store.row_id[rows[0]])
    return rows, int(index)

def decide(model, head, h):
    a = model.run("mm", -1, a=head["w1"], b=h[:, None])
    a = model.run("relu", -1, x=a, s=int(head["s1"]))
    return int(model.run("argmax", -1, x=model.run("mm", -1, a=head["w2"], b=a)))

def pipeline(model, store, query, n=NEW_TOKENS):
    model.reset()
    rows, index = retrieve(model, store, store.tok.encode(query))
    tokens, h = model.generate(store.docs[index], n)
    action = decide(model, np.load(HEAD), h) if HEAD.exists() else None
    return {"rows": rows.tolist(), "index": index, "text": store.tok.decode(tokens), "tokens": tokens, "action": action}

if __name__ == "__main__":
    model = llm_int.Int()
    store = Store(model)
    for query in ("The dog found a ball.", "Lily was sad.", "a car"):
        r = pipeline(model, store, query)
        print(query, "->", [SNIPPETS[i] for i in r["rows"]])
        print("  ", r["text"].replace("\n", " "), "=>", None if r["action"] is None else ACTIONS[r["action"]])
