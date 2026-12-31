// One robot control tick, bit-exact with robot_int.tick (see FORMATS.md)
static int32_t isin(int32_t a) {
    int n = ((a + 8) >> 4) & 4095, r = n & 1023, k = n >> 10;
    int32_t v = sin_tab[(k & 1) ? 1024 - r : r];
    return (k & 2) ? -v : v;
}

static void requant_n(int32_t *x, int n, int s) {
    for (int i = 0; i < n; i++) x[i] = requant(x[i], s);
}

// DH transform j = Rz(angle) * constant link
static void joint(int j, int32_t *A) {
    int32_t s = isin(q[j]), c = isin(q[j] + 16384);
    int32_t Rz[16] = {c, -s, 0, 0, s, c, 0, 0, 0, 0, 16384, 0, 0, 0, 0, 16384};
    mm(Rz, link_tab + 16 * j, A, 4, 4, 4);
    requant_n(A, 16, 14);
}

static void fk(void) {
    int32_t a[16], p[2][16], *prev = p[0];
    joint(0, prev);
    for (int j = 1; j < 6; j++) {
        int32_t *next = j == 5 ? T_end : p[j & 1];
        joint(j, a);
        mm(prev, a, next, 4, 4, 4);
        requant_n(next, 16, 14);
        prev = next;
    }
}

// acc = W*in + b, then requantise and clamp to [lo, hi]
static void layer(const int32_t *W, const int32_t *b, const int32_t *in, int32_t *out, int m, int k, int s, int lo, int hi) {
    mm(W, in, out, m, k, 1);
    for (int i = 0; i < m; i++) {
        int32_t v = requant(out[i] + b[i], s);
        out[i] = v < lo ? lo : v > hi ? hi : v;
    }
}

int main(void) {
    int32_t err[6], x[23];

    MARK(1);
    search_load(times, 256);

    MARK(2);
    sort_u32(scan, sorted, 64);
    int32_t med = sorted[32], p10 = sorted[6];

    MARK(3);
    int i = search_find(times, 256, T_NOW);
    if (i < 0) i = 255;                        // miss: hold the last waypoint
    idx[0] = i;
    const int32_t *target = waypoints + 4 * i + 2 * i;
    for (int j = 0; j < 6; j++) err[j] = target[j] - q[j];

    MARK(4);
    fk();

    MARK(5);
    for (int j = 0; j < 6; j++) {
        x[j] = q[j] >> 1;
        x[6 + j] = qd[j] >> 1;
        x[12 + j] = sat16(err[j] * 2);
    }
    for (int j = 0; j < 3; j++) x[18 + j] = T_end[4 * j + 3] >> 1;
    x[21] = sat16(med * 8);
    x[22] = sat16(p10 * 8);
    layer(w0, b0, x, h1, 56, 23, SHIFT0, 0, 32767);
    layer(w1, b1, h1, h2, 56, 56, SHIFT1, 0, 32767);
    layer(w2, b2, h2, cmd, 6, 56, SHIFT2, -16384, 16384);

    MARK(6);
    return 0;
}
