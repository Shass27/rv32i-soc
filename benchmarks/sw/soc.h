// SoC drivers. VARIANT: 0 CPU only, 1 accelerator + plain copy loop, 2 accelerator + unrolled copy, 3 accelerator + DMA
#pragma once
#include <stdint.h>

#define REG(a) (*(volatile uint32_t *)(a))
#define MARK(id) (REG(0xFFF0) = (id))          // tb_bench.v logs the cycle of each marker store
#define OUT __attribute__((section(".out"), used))

#define MAT_A ((volatile int32_t *)0x40000000) // int32 A[4][256]
#define MAT_B ((volatile int32_t *)0x40001000) // int32 B[256][4]
#define MAC_C ((volatile int32_t *)0x10000000) // C[r][c] at word 2*(4r+c), low half first

static inline int32_t sat16(int32_t x) { return x > 32767 ? 32767 : x < -32768 ? -32768 : x; }
static inline int32_t requant(int32_t x, int s) { return sat16((x + (1 << (s - 1))) >> s); }

// word copy into an accelerator or between buffers
static inline void copy(volatile int32_t *d, const int32_t *s, int n) {
#if VARIANT == 3
    REG(0x20000000) = (uint32_t)s;
    REG(0x20000004) = (uint32_t)d;
    REG(0x20000008) = n;
    REG(0x2000000C) = 1;                       // CPU is frozen until the copy ends
    __asm__ volatile("" ::: "memory");
#else
#if VARIANT == 2
    for (; n >= 16; n -= 16, d += 16, s += 16) {
        d[0] = s[0];   d[1] = s[1];   d[2] = s[2];   d[3] = s[3];
        d[4] = s[4];   d[5] = s[5];   d[6] = s[6];   d[7] = s[7];
        d[8] = s[8];   d[9] = s[9];   d[10] = s[10]; d[11] = s[11];
        d[12] = s[12]; d[13] = s[13]; d[14] = s[14]; d[15] = s[15];
    }
#endif
    for (int i = 0; i < n; i++) d[i] = s[i];
#endif
}

// C[M][N] = A[M][K] * B[K][N], low 32 bits, K <= 256
static void mm(const int32_t *A, const int32_t *B, int32_t *C, int M, int K, int N) {
#if VARIANT == 0
    for (int i = 0; i < M; i++)
        for (int j = 0; j < N; j++) {
            int32_t acc = 0;
            const int32_t *a = A + i * K, *b = B + j;
            for (int k = 0; k < K; k++, b += N) acc += a[k] * *b;
            C[i * N + j] = acc;
        }
#else
    REG(0x10008000) = 0x40000000;
    REG(0x10008004) = K;
    for (int j0 = 0; j0 < N; j0 += 4) {
        int nc = N - j0 < 4 ? N - j0 : 4;
        if (N == 4) copy(MAT_B, B, 4 * K);
        else                                   // strided, so the DMA cannot do it
            for (int j = 0; j < nc; j++) {
                const int32_t *b = B + j0 + j;
                volatile int32_t *w = MAT_B + j;
                for (int k = 0; k < K; k++, b += N, w += 4) *w = *b;
            }
        const int32_t *a = A;
        int32_t *out = C + j0;
        for (int i = 0; i < M; i += 4) {
            int nr = M - i < 4 ? M - i : 4;
            for (int r = 0; r < nr; r++, a += K) copy(MAT_A + 256 * r, a, K);
            REG(0x10008008) = 1;
            while (!(REG(0x1000800C) & 2)) ;
            const volatile int32_t *res = MAC_C;
            for (int r = 0; r < nr; r++, res += 8, out += N)
                for (int c = 0; c < nc; c++) out[c] = res[2 * c];
        }
    }
#endif
}

// ascending unsigned sort, src is clobbered
static void sort_u32(uint32_t *src, uint32_t *dst, int n) {
#if VARIANT == 0
    uint32_t *a = src, *b = dst;               // bottom-up merge sort, same algorithm as wb_sort
    for (int w = 1; w < n; w <<= 1) {
        for (int i = 0; i < n; i += 2 * w) {
            int p = i, mid = i + w < n ? i + w : n, q = mid, end = i + 2 * w < n ? i + 2 * w : n;
            for (int k = i; k < end; k++)
                b[k] = (q >= end || (p < mid && a[p] <= a[q])) ? a[p++] : a[q++];
        }
        uint32_t *t = a; a = b; b = t;
    }
    if (a != dst) for (int i = 0; i < n; i++) dst[i] = a[i];
#else
    REG(0x30000000) = (uint32_t)src;
    REG(0x30000004) = (uint32_t)dst;
    REG(0x30000008) = n;
    REG(0x3000000C) = 1;
    while (!(REG(0x30000010) & 2)) ;
    __asm__ volatile("" ::: "memory");
#endif
}

// signed exact-match search; load once, then find many times
static inline void search_load(const int32_t *tab, int n) {
#if VARIANT != 0
    copy((volatile int32_t *)0x50000000, tab, n);
    REG(0x50008008) = n;
#endif
}
static inline int32_t search_find(const int32_t *tab, int n, int32_t key) {
#if VARIANT == 0
    int lo = 0, hi = n;
    while (lo < hi) { int m = (lo + hi) >> 1; if (tab[m] < key) lo = m + 1; else hi = m; }
    return lo < n && tab[lo] == key ? lo : -1;
#else
    REG(0x5000800C) = key;
    REG(0x50008000) = 1;
    while (!(REG(0x50008004) & 2)) ;
    return REG(0x50008010);
#endif
}
