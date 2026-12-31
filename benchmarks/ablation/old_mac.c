// 4xK times KxN on the old one-element-per-clock MAC. Bt is B stored by column, so the DMA can copy it too.
int main(void) {
    MARK(1);
    REG(0x10008008) = K;
    for (int c = 0; c < N; c++) {              // each column stays loaded while the 4 rows are swapped in
        copy((volatile int32_t *)0x10004000, Bt + c * K, K);
        for (int r = 0; r < 4; r++) {
            copy((volatile int32_t *)0x10000000, A + r * K, K);
            REG(0x10008000) = 3;               // clear the accumulator and start
            while (!(REG(0x10008004) & 2)) ;
            C[r * N + c] = REG(0x1000800C);
        }
    }
    MARK(2);
    return 0;
}
