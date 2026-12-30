// RAG + LLM + decision pipeline, one STAGE per build; arithmetic is defined in FORMATS.md
#define P(i) do { __asm__ volatile("" ::: "memory"); MARK(i); __asm__ volatile("" ::: "memory"); } while (0)

#if defined(__riscv_mul) || defined(__riscv_zmmul)
static inline int32_t mul(int32_t a, int32_t b) { return a * b; }
#else
int32_t __mulsi3(int32_t, int32_t);            // called directly to keep the operand order
#define mul __mulsi3
#endif
// software multiply time grows with the second operand, so keep it non-negative
static inline int32_t smul(int32_t big, int32_t small) { return small < 0 ? -mul(big, -small) : mul(big, small); }
// requant for any shift, saturating to lim (32767 keeps the full int16 range)
static inline int32_t rq(int32_t x, int s, int lim) {
    x = s > 0 ? (x + (1 << (s - 1))) >> s : (int32_t)((uint32_t)x << -s);
    int lo = lim == 32767 ? -32768 : -lim;
    return x > lim ? lim : x < lo ? lo : x;
}
static inline int bitlen(uint32_t n) { int b = 0; while (n) { n >>= 1; b++; } return b; }
static inline int argmax(const int32_t *x, int n) { int m = 0; for (int i = 1; i < n; i++) if (x[i] > x[m]) m = i; return m; }

#if STAGE == S_QKV || STAGE == S_WO || STAGE == S_NORM || STAGE == S_RETR
// RMS normalisation of each column of a 64 x n block, output Q12
static void rmsnorm(const int32_t *x, int32_t *y, int n) {
    int32_t r[64], ss;
    for (int j = 0; j < n; j++) {
        uint32_t big = 0;
        for (int i = 0; i < 64; i++) { int32_t v = x[i * n + j]; uint32_t a = v < 0 ? -v : v; if (a > big) big = a; }
        int t = bitlen(big) - 12;
        if (t < 0) t = 0;
        for (int i = 0; i < 64; i++) r[i] = x[i * n + j] >> t;
        mm(r, r, &ss, 1, 64, 1);
        if (!ss) { for (int i = 0; i < 64; i++) y[i * n + j] = 0; continue; }
        int z = (bitlen(ss) - 9) & ~1;
        int32_t g = INVSQRT[(z >= 0 ? ss >> z : ss << -z) - 256];
        for (int i = 0; i < 64; i++) y[i * n + j] = rq(smul(g, r[i]), 3 + (z >> 1), 32767);
    }
}
#endif

#if STAGE == S_QKV || STAGE == S_ATT
// rotary embedding of one 8 x NT head
static void rope(const int32_t *x, int32_t *y) {
    for (int f = 0; f < 4; f++)
        for (int j = 0; j < NT; j++) {
            int32_t a = x[2 * f * NT + j], b = x[(2 * f + 1) * NT + j], c = COS[4 * j + f], s = SIN[4 * j + f];
            y[2 * f * NT + j] = rq(smul(c, a) - smul(s, b), 14, 16383);
            y[(2 * f + 1) * NT + j] = rq(smul(s, a) + smul(c, b), 14, 16383);
        }
}
#endif

#if STAGE == S_EMBED
int main(void) {
    P(1);
    for (int i = 0; i < 64 * NT; i++) y[i] = rq(x[i], SH, 32767);
    P(2); return 0;
}
#elif STAGE == S_QKV
static int32_t h[64 * NT], aq[64 * NT], ak[32 * NT], av[32 * NT];
int main(void) {
    P(1);
    rmsnorm(x, h, NT);
    P(2);
    mm(wq, h, aq, 64, 64, NT);
    mm(wk, h, ak, 32, 64, NT);
    mm(wv, h, av, 32, 64, NT);
    P(3);
    for (int i = 0; i < 64 * NT; i++) q[i] = rq(aq[i], SQ, 16383);
    for (int i = 0; i < 32 * NT; i++) { ak[i] = rq(ak[i], SK, 16383); v[i] = rq(av[i], SV, 32767); }
    for (int i = 0; i < 4; i++) rope(ak + 8 * NT * i, k + 8 * NT * i);
    P(4); return 0;
}
#elif STAGE == S_ATT
static int32_t qr[64 * NT], qt[8][8 * NT], sc[8][NT * KEYS], pt[8][KEYS * NT], o[8][8 * NT];
// row j of the scores sees keys 0..POS+j; the result is stored transposed for the value mix
static void softmax(const int32_t *s, int32_t *p) {
    for (int j = 0; j < NT; j++, s += KEYS) {
        int n = POS + j + 1;
        int32_t top = s[0], e[KEYS];
        uint32_t total = 0;
        for (int k = 1; k < n; k++) if (s[k] > top) top = s[k];
        for (int k = 0; k < n; k++) {
            uint32_t d = (uint32_t)(top - s[k]) >> SH;
            e[k] = EXP[d < 767 ? d : 767];
            total += e[k];
        }
        int z = bitlen(total) - 10;
        int32_t r = RECIP[(total >> z) - 512];
        for (int k = 0; k < KEYS; k++) p[k * NT + j] = k < n ? rq(mul(r, e[k]), 9 + z, 32767) : 0;
    }
}
int main(void) {
    P(1);
    for (int i = 0; i < 8; i++) {
        rope(q + 8 * NT * i, qr + 8 * NT * i);
        for (int j = 0; j < NT; j++)
            for (int d = 0; d < 8; d++) qt[i][8 * j + d] = qr[(8 * i + d) * NT + j];
    }
    P(2);
    for (int i = 0; i < 8; i++) mm(qt[i], kc + 8 * KEYS * (i >> 1), sc[i], NT, 8, KEYS);
    P(3);
    for (int i = 0; i < 8; i++) softmax(sc[i], pt[i]);
    P(4);
    for (int i = 0; i < 8; i++) mm(vc + 8 * KEYS * (i >> 1), pt[i], o[i], 8, KEYS, NT);
    P(5);
    for (int i = 0; i < 8; i++)
        for (int j = 0; j < 8 * NT; j++) heads[8 * NT * i + j] = rq(o[i][j], 15, 32767);
    P(6); return 0;
}
#elif STAGE == S_WO
static int32_t acc[64 * NT];
int main(void) {
    P(1);
    mm(wo, heads, acc, 64, 64, NT);
    P(2);
    for (int i = 0; i < 64 * NT; i++) xo[i] = sat16(x[i] + rq(acc[i], SH, 32767));
    rmsnorm(xo, h, NT);
    P(3); return 0;
}
#elif STAGE == S_LIN
static int32_t acc[172 * NT];
int main(void) {
    P(1);
    mm(w, h, acc, 172, 64, NT);
    P(2);
    for (int i = 0; i < 172 * NT; i++) y[i] = rq(acc[i], SH, 32767);
    P(3); return 0;
}
#elif STAGE == S_GATE
static int32_t g[172 * NT], acc[64 * NT];
int main(void) {
    P(1);
    for (int i = 0; i < 172 * NT; i++) {
        int32_t a = h1[i];
        uint32_t t = (uint32_t)(a < 0 ? -a : a) >> (FA - 6);
        int32_t u = (a > 0 ? a : 0) - (t < 1024 ? rq(SILU[t], 14 - FA, 32767) : 0);
        g[i] = rq(smul(h3[i], u), S1, 32767);
    }
    P(2);
    mm(w2, g, acc, 64, 172, NT);
    P(3);
    for (int i = 0; i < 64 * NT; i++) xo[i] = sat16(x[i] + rq(acc[i], S2, 32767));
    P(4); return 0;
}
#elif STAGE == S_NORM
int main(void) { P(1); rmsnorm(x, h, NT); P(2); return 0; }
#elif STAGE == S_CLS
int main(void) { P(1); mm(w, h, z, 128, 64, 1); P(2); return 0; }
#elif STAGE == S_ARGMAX
int main(void) { P(1); idx[0] = argmax(z, 512); P(2); return 0; }
#elif STAGE == S_RETR
static int32_t pooled[64], y[64];
static uint32_t keys[128], ranked[128];
int main(void) {
    P(1);
    mm(eq, ones, pooled, 64, NQ, 1);
    P(2);
    rmsnorm(pooled, y, 1);
    for (int i = 0; i < 64; i++) qv[i] = rq(y[i], 8, 127);
    P(3);
    mm(vectors, qv, scores, 128, 64, 1);
    P(4);
    for (int i = 0; i < 128; i++) keys[i] = (uint32_t)(scores[i] + (1 << 23)) << 7 | i;
    P(5);
    sort_u32(keys, ranked, 128);
    P(6);
    for (int i = 0; i < 4; i++) rows[i] = ranked[127 - i] & 127;
    P(7);
    search_load(sorted_ids, 128);
    P(8);
    idx[0] = search_find(sorted_ids, 128, row_id[rows[0]]);
    P(9); return 0;
}
#elif STAGE == S_HEAD
static int32_t a[32];
int main(void) {
    P(1);
    mm(w1, h, a, 32, 64, 1);
    P(2);
    for (int i = 0; i < 32; i++) { int32_t t = rq(a[i], S1, 32767); a[i] = t > 0 ? t : 0; }
    P(3);
    mm(w2, a, z, 4, 32, 1);
    P(4);
    act[0] = argmax(z, 4);
    P(5); return 0;
}
#endif
