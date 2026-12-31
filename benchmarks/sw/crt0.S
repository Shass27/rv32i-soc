.section .text.init
.globl _start
_start:
    li   sp, 0xFFE0
    call main
    li   t0, 0xFFF0          # end marker
    li   t1, 0xFFFF
    sw   t1, 0(t0)
1:  j    1b
