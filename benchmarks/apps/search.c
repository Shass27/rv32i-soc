int main(void) {
    MARK(1); search_load(tab, LEN);
    MARK(2); for (int i = 0; i < Q; i++) idx[i] = search_find(tab, LEN, keys[i]);
    MARK(3); return 0;
}
