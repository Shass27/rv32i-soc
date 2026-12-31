# Robot tick: integer formats (reference: robot_int.py)

`>>` is arithmetic. `sat16` clamps to [-32768, 32767]. `rq(x,s) = sat16((x + (1<<(s-1))) >> s)`.
`mm(A,B)` = plain int32 matrix product (K <= 256). Angles are binary: 65536 = 1 turn. Tick = 10 ms.

| Array | Shape | dtype | Format |
|---|---|---|---|
| scan | 64 | uint32 | mm, 0..4095 |
| times | 256 | int32 | ms, sorted, 10 ms grid; t (scalar) same |
| waypoints | 256x6 | int32 | binary angle |
| q, target, err | 6 | int32 | binary angle |
| qd | 6 | int32 | binary angle per second, int16 range |
| sin_tab (npz) | 1025 | int32 | Q14, round(16384*sin(k*pi/2048)) |
| link (npz) L[j] | 6x4x4 | int32 | rotation Q14, column 3 = Q4 mm, L[3][3]=1<<14 |
| Rz, A[j], T[j] | 4x4 | int32 | same format as L |
| pos | 3 | int32 | Q4 mm (T[5][0..2][3]) |
| x | 23 | int32 | Q12 |
| w0, b0 | 56x23, 56 | int32 | w int8 range x 2^-wexp[0]; b Q(12+wexp[0]) |
| w1, b1 | 56x56, 56 | int32 | same, with fmt[1], wexp[1] |
| w2, b2 | 6x56, 6 | int32 | same, with fmt[2], wexp[2] |
| shift, wexp, fmt | 3, 3, 4 | int32 | read from npz; fmt = activation Q of x, h1, h2, cmd |
| cmd | 6 | int32 | Q14 in [-16384, 16384], fraction of 4 rad/s^2 |

`wf*`, `bf*` in policy.npz are float weights for testing only; C does not need them.

## Order of operations
1. `s = sort_unsigned(scan)`; `median = s[32]`; `p10 = s[6]`.
2. `i = search_signed(times, t)`; if not found, `i = 255`. `target = waypoints[i]`; `err = target - q` (no wrap).
3. `isin(a)`: `n = ((a+8)>>4) & 4095; r = n & 1023; k = n>>10; v = sin_tab[(k&1) ? 1024-r : r]; return (k&2) ? -v : v`.
4. For j = 0..5: `s = isin(q[j]); c = isin(q[j]+16384)`; `Rz = [[c,-s,0,0],[s,c,0,0],[0,0,16384,0],[0,0,0,16384]]`; `A[j] = rq(mm(Rz, L[j]), 14)`.
5. `T[0] = A[0]`; for j = 1..5: `T[j] = rq(mm(T[j-1], A[j]), 14)`. (11 mm calls total.)
6. `x[0..5] = q>>1`; `x[6..11] = qd>>1`; `x[12..17] = sat16(err<<1)`; `x[18..20] = pos>>1`; `x[21] = sat16(median<<3)`; `x[22] = sat16(p10<<3)`.
7. `h1 = max(0, rq(mm(w0, x) + b0, shift[0]))` (x is a 23x1 column).
8. `h2 = max(0, rq(mm(w1, h1) + b1, shift[1]))`.
9. `cmd = clamp(rq(mm(w2, h2) + b2, shift[2]), -16384, 16384)`.
