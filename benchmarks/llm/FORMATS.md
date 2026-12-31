# Integer formats for the LLM + RAG pipeline

## Model files (`weights/`, fetched by `fetch.py`, parsed with struct/numpy only)
Source: `https://huggingface.co/karpathy/tinyllamas/resolve/main/stories260K/<file>`. Licence: MIT (model card of karpathy/tinyllamas).

| file | bytes | sha256 |
|---|---|---|
| stories260K.bin | 1056540 | b0a507e7ad0f626624f17112325e66691f9076d622e1d3274d103d00299f2696 |
| tok512.bin | 6227 | 037cb335abb25d1fa9e8ecae30ed2a3a8ace9302862ebcdc05d51a6bbb10c312 |

dim 64, hidden 172, 5 layers, 8 heads (size 8), 4 KV heads (head i uses KV head i/2), vocab 512, tied output.

## Arrays (Qn = real value x 2^n; export values from Python, do not recompute in C)
| name (Python) | shape | format |
|---|---|---|
| `w["emb"]` E | 512x64 | int8 range, Q6 |
| `w["out"]` = E x final norm gain | 512x64 | int8 range, Q5; 4 row chunks of 128 |
| `w["wq",l]` (norm gain and 1/sqrt 8 folded) | 64x64 | int8, Q of l=0..4: 6,6,6,6,7 |
| `w["wk",l]` (norm gain folded) | 32x64 | int8, Q5 all layers |
| `w["wv",l]` (norm gain folded) | 32x64 | int8, Q 9,8,8,8,7 |
| `w["wo",l]` | 64x64 | int8, Q 7,8,8,8,7 |
| `w["w1",l]` (norm gain folded) | 172x64 | int8, Q 8,7,7,7,7 |
| `w["w3",l]` (norm gain folded) | 172x64 | int8, Q 8,8,8,7,7 |
| `w["w2",l]` | 64x172 | int8, Q 7 all layers |
| INVSQRT[i] = round(2^18/sqrt(i+256.5)) | 768 | int16 |
| EXP[i] = round(32767 exp(-i/64)) | 768 | int16 Q15 |
| RECIP[i] = round(2^24/(i+512.5)) | 512 | int16 |
| SILU_G[i] = round(2^14 t/(1+e^t)), t=(i+.5)/64 | 1024 | int16 Q14 |
| COS, SIN [pos][f] = angle pos/10000^(2f/8) | 256x4 each | int16 Q14 |
| `head.npz` w1, w2, s1 (scalar shift) | 32x64, 4x32 | int8 range |
| `Store.vectors` / `.row_id` | 128x64 / 128 | int8 / int32 ID of each row |
| `Store.sorted_ids` / `.docs` | 128 / 128 lists | int32 ascending / token IDs in the same order |

Activations are int16, one column per token (64 x n, n = 1..4). Residual x: Q11. RMSNorm output: Q12.

| per layer 0..4 | q | k | v | h1 | h3 | g |
|---|---|---|---|---|---|---|
| frac bits | 10,10,10,10,11 | 9 all | 14,14,13,13,12 | 12 all | 12,13,13,12,12 | 12,12,11,12,11 |

## Primitives
- `mm(A,B)`: int32 matrix product, inner K <= 256, asserted to fit int32. No scaling.
- `requant(x,s,lim)`: s>0: (x+(1<<(s-1)))>>s (arithmetic); else x<<-s. Saturate to [-32768,32767]; if lim given (16383 or 127), to [-lim,lim].
- `add(a,b)`: int16 saturating. `relu(x,s)`: max(requant(x,s),0). `argmax`: first maximum.
- `rmsnorm(x)` per column: t=max(0,bitlen(max|x|)-12); r=x>>t; ss=sum r^2 (int32; diagonal of mm(r^T,r)); ss=0 gives 0. z=(bitlen(ss)-9)&~1; n = z>=0 ? ss>>z : ss<<-z (256..1023); y=requant(r*INVSQRT[n-256], 3+z/2) (z/2 >= -4, so shift >= -1).
- `rope(x,pos)`: 8 x n, column j at position pos+j, pairs f=0..3: y[2f]=requant(a*COS-b*SIN,14,16383), y[2f+1]=requant(a*SIN+b*COS,14,16383), a=x[2f], b=x[2f+1].
- `softmax(s,sh,start)`: s is n x keys; row j uses keys 0..start+j, the rest is 0. e=EXP[min((max-s)>>sh,767)] (difference as unsigned 32-bit); total=sum e; z=bitlen(total)-10; p=min(requant(e*RECIP[(total>>z)-512], 9+z), 32767). Q15.
- `silu_mul(a,b,fa,s)`: t=|a|>>(fa-6); g = t<1024 ? SILU_G[t] : 0; y=requant((max(a,0)-requant(g,14-fa))*b, s).

## One step (n tokens at positions pos..pos+n-1; prefill n=4, last group may be shorter; decode n=1)
1. x = requant(E[tokens]^T, 6-11)   (left shift by 5)
2. Each layer, with Q(w) = that matrix's exponent above, NF=12, XF=11:
   1. h = rmsnorm(x)
   2. q = requant(mm(wq,h), 12+Q(wq)-fq, 16383); k likewise with fk, 16383; v with fv, int16
   3. rope each KV head of k at pos, append k and v to the cache (8 x keys, keys = pos+n <= 256)
   4. per head i=0..7: qh=rope(q[8i:8i+8],pos); S=mm(qh^T, K[i/2]) (n x keys); P=softmax(S, fq+fk-6, pos); o=requant(mm(V[i/2], P^T), 15) (8 x n, Q fv)
   5. a = requant(mm(wo, concat o), fv+Q(wo)-11); x = add(x,a)
   6. h = rmsnorm(x); h1 = requant(mm(w1,h), 12+Q(w1)-f1); h3 likewise with f3
   7. g = silu_mul(h1, h3, f1, f1+f3-fg)
   8. m = requant(mm(w2,g), fg+Q(w2)-11); x = add(x,m)
3. h = rmsnorm(x) (Q12, the head input); logits = mm(out chunk, h) for 4 chunks of 128 rows, int32.
Greedy: argmax of the last column; stop on token 1 or 2. Results do not depend on how tokens are grouped.

## Pipeline (`rag_int.pipeline`)
1. Query tokens (tokenised off-device, BOS first). pooled = mm(E[tokens]^T, ones(T x 1)); y = rmsnorm(pooled); qv = requant(y, 8, 127). Document vectors are built the same way.
2. scores = mm(vectors, qv) (128 x 1); key = ((score + 2^23) << 7) | row (uint32).
3. sort ascending (unsigned); top-4 rows = last four keys reversed, `& 127`.
4. search(sorted_ids, row_id[top row]) (signed, exact match) gives the index into docs.
5. Prompt = docs[index]; prefill, then greedy 40 new tokens (fewer on BOS/EOS).
6. Head on h of the last processed token: a = relu(mm(w1,h), s1); action = argmax(mm(w2,a)); 0 girl, 1 boy, 2 animal, 3 thing.

## Jobs
`Int(trace=True).trace` lists {name, layer, pos, inputs, output}; `OPS[name](**inputs)` replays one. layer -1 = embedding/retrieval, 5 = final/head.
Largest job is under 56 KB as int32 (lookup tables are constants, not counted).
