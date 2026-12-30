// Random accelerator work: matrix product, raw 64-bit tile, search, and SORT running during CPU stores and a DMA copy
int main(void) {
    MARK(1);
    mm(A, B, C, M, K, N);

    for (int r = 0; r < 4; r++) copy(MAT_A + 256 * r, A2 + r * K2, K2);
    copy(MAT_B, B2, 4 * K2);
    REG(0x10008004) = K2;
    REG(0x10008008) = 1;
    while (!(REG(0x1000800C) & 2)) ;
    for (int i = 0; i < 32; i++) tile[i] = MAC_C[i];

    search_load(tab, LEN);
    for (int i = 0; i < Q; i++) idx[i] = search_find(tab, LEN, keys[i]);

    REG(0x30000000) = (uint32_t)src;
    REG(0x30000004) = (uint32_t)dst;
    REG(0x30000008) = NS;
    REG(0x3000000C) = 1;
    for (int i = 0; i < NP; i++) {
        ((volatile int32_t *)p)[i] = i * 3 - 7;
        if (i == AT) copy(moved, from, NQ);
    }
    while (!(REG(0x30000010) & 2)) ;
    __asm__ volatile("" ::: "memory");
    MARK(2);
    return 0;
}
