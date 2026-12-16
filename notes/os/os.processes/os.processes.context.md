# Context switching and CPU state

Sources: OSTEP, GFG-OS-QUESTIONS

## 2026-12-16T05:21:35Z

Timer interrupt traps to kernel mode on a kernel stack. OS saves CPU context (PC, SP, flags, registers) into the thread's TCB/PCB in kernel memory, then restores another thread's. Thread switch = save/restore CPU context only (same page tables/TLB). Process switch additionally loads new page-table base register (e.g. CR3) from PCB and invalidates/tags TLB. TLB miss is not a 'cache fault'; page tables live in RAM, translations cached in TLB.

_Session: 20261216-051453-e34434_

## 2026-12-16T05:42:57Z

Switch overhead = direct (trap/mode switch, save/restore registers, scheduler bookkeeping) + indirect (TLB flush/refill misses, cold instruction/data caches, predictor state). Amortization trade-off: longer quantum lowers overhead but hurts responsiveness; PCID/ASID tags reduce TLB cost; cache affinity matters in scheduling.

_Session: 20261216-051453-e34434_

## 2026-12-16T05:55:30Z

Units: 1 ms = 1000 µs = 1,000,000 ns. Quantum = time slice before timer preemption. Overhead fraction per cycle = switch overhead / (quantum + overhead). With 1 ms quantum, 20 µs direct + 200 µs indirect: process switch ≈ 220/1220 ≈ 18%; thread switch ≈ 20/1020 ≈ 2%. Doubling quantum halves overhead fraction; worst-case wait for N runnable threads grows ≈ (N−1)×quantum.

_Session: 20261216-051453-e34434_
