# OS roles, kernel, and resource management

Sources: OSTEP, GFG-OS-QUESTIONS

## 2026-12-10T06:07:41Z

Program = passive executable file on disk; process = running instance owning an address space; process contains one or more threads. What runs on a core is a thread; the scheduler (kernel) picks it. A thread's execution state = its context: CPU register values incl. the program counter (next instruction) + stack. Continuity is simulated: timer interrupt -> scheduler -> context switch (save current context, load next) each time slice. Virtual memory: each process has its own virtual address space; translation virtual->physical is done by the CPU's MMU using that process's page table (maintained by the OS); the process holds virtual addresses, never pointers to physical pages. Process requests kernel services (open file, allocate memory) via a system call, which traps into kernel mode.

_Session: 20261210-054130-04af87_

## 2026-12-10T06:23:09Z

Dual-mode operation: the CPU has (at least) two privilege levels — user mode and kernel mode — a flag in a CPU status register. Privileged instructions (I/O, programming the timer, editing page tables, halt) execute only in kernel mode; running them in user mode raises an exception. A system call is a deliberate trap: the process puts a syscall number and arguments in registers, executes a trap instruction (e.g. syscall on x86-64); the CPU switches to kernel mode and jumps to a fixed kernel entry point (trap handler); the kernel validates arguments and performs the privileged work; a return-from-trap instruction switches back to user mode, resuming at the instruction after the trap. malloc() is NOT a system call — it is a user-space library allocator managing the heap; when the heap needs more room it invokes the brk/mmap system calls, and the kernel (privileged) updates the process's page table and allocates physical pages. Entry into the kernel happens three ways: hardware interrupt (e.g. timer, asynchronous), exception/fault (e.g. page fault, invalid instruction), and system call (deliberate trap) — all force kernel mode.

_Session: 20261210-054130-04af87_
