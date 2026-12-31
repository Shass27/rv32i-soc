"""Train the 64-32-4 decision head on integer-model hidden states (Apple GPU) and export int8."""
import re
import numpy as np
import torch
import float_ref
import llm_int
import rag_int

PER_CLASS, LEN = 250, 60
# openers steer generation; the label comes from the finished text
OPENERS = [["little girl", "girl named Mia"], ["little boy", "boy named Tom"],
           ["little dog", "little cat", "little bird"], ["big red car", "big tree", "little boat"]]
WORDS = ["girl|Lily|Mia|Sue|Amy|Anna|Lucy", "boy|Tom|Tim|Timmy|Ben|Max|Jack",
         "dog|cat|bird|bunny|bear|fish|frog|rabbit|puppy", "car|truck|train|boat|tree|house|robot|rock"]

def label(text):
    """Class of the protagonist = the category word that appears first in the story."""
    hits = [(m.start(), c) for c, w in enumerate(WORDS) if (m := re.search(rf"\b({w})\b", text))]
    return min(hits)[1] if hits else None

def dataset(seed=0):
    rng, fm, im, tok = np.random.default_rng(seed), float_ref.Float(), llm_int.Int(), float_ref.Tokenizer()
    X, y, story, last = [], [], [], []
    for i in range(4 * PER_CLASS):
        opener = OPENERS[i % 4][(i // 4) % len(OPENERS[i % 4])]
        prompt = tok.encode("Once upon a time, there was a " + opener)
        ids = float_ref.generate(fm, prompt, LEN - len(prompt), 0.8, rng)
        c = label(tok.decode(ids))
        if c is None:
            continue
        im.reset()
        h = np.concatenate([im.step(ids[j:j + 4], logits=False)[1] for j in range(0, len(ids), 4)])
        keep = sorted({*range(len(prompt), len(ids), 4), len(ids) - 1})
        X.append(h[keep]); y += [c] * len(keep); story += [i] * len(keep); last += [j == len(ids) - 1 for j in keep]
    return np.concatenate(X), np.array(y), np.array(story), np.array(last)

def quant8(a):
    s = int(np.floor(np.log2(127 / np.abs(a).max())))
    return np.clip(np.round(a * 2.0**s), -127, 127).astype(np.int64), s

def predict(head, X):
    a = rag_int.relu(llm_int.mm(head["w1"], X.T), int(head["s1"]))
    return llm_int.mm(head["w2"], a).argmax(0)

if __name__ == "__main__":
    assert torch.backends.mps.is_available(), "Apple GPU (mps) not available"
    device = torch.device("mps")
    print("device:", device)
    torch.manual_seed(0)
    X, y, story, last = dataset()
    test = np.isin(story, np.random.default_rng(1).permutation(np.unique(story))[: len(np.unique(story)) // 5])
    Xt = torch.tensor(X[~test] / 4096, dtype=torch.float32, device=device)
    yt = torch.tensor(y[~test], device=device)
    net = torch.nn.Sequential(torch.nn.Linear(64, 32, bias=False), torch.nn.ReLU(),
                              torch.nn.Linear(32, 4, bias=False)).to(device)
    opt = torch.optim.AdamW(net.parameters(), lr=1e-2, weight_decay=0.1)
    for _ in range(400):
        opt.zero_grad()
        torch.nn.functional.cross_entropy(net(Xt), yt).backward()
        opt.step()
    w1, s1 = quant8(net[0].weight.detach().cpu().numpy())
    w2, s2 = quant8(net[2].weight.detach().cpu().numpy())
    head = {"w1": w1, "s1": s1, "w2": w2}  # hidden stays Q12, logits are raw int32
    np.savez(rag_int.HEAD, **head)
    hit = predict(head, X) == y
    majority = np.bincount(y[~test]).argmax()
    print("stories %d/%d, samples %d/%d" % (len(set(story[~test])), len(set(story[test])), (~test).sum(), test.sum()))
    for name, m in (("all held-out positions", test), ("held-out last token", test & last)):
        print("%s: int accuracy %.3f, majority baseline %.3f" % (name, hit[m].mean(), (y[m] == majority).mean()))
    print("train int accuracy %.3f, class counts %s" % (hit[~test].mean(), np.bincount(y)))
