// Sign-aware shift-add multiply that replaces libgcc's __mulsi3, wrapped around an unchanged benchmark source (SRC)
__attribute__((noinline, used)) int32_t __mulsi3(int32_t a, int32_t b) {
    uint32_t x = a < 0 ? -(uint32_t)a : a, y = b < 0 ? -(uint32_t)b : b, r = 0;
    if (x < y) { uint32_t t = x; x = y; y = t; }   // loop over the smaller magnitude
    for (; y; y >>= 1, x <<= 1) if (y & 1) r += x;
    return (a ^ b) < 0 ? -r : r;
}
#include SRC
