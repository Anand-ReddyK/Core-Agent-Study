# User mode, kernel mode, system calls, and interrupts

Sources: OSTEP, GFG-OS-QUESTIONS

## 2026-12-11T06:11:48Z

System call trace: a user-space wrapper places the syscall number and arguments in ABI-defined locations and executes a special trap/syscall instruction. Hardware plus kernel entry code preserve resumable user state, enter kernel mode at a controlled entry point, validate and dispatch the request, then use a privileged return mechanism to restore user state and user mode. A mode switch does not imply a context switch: usually the same thread executes kernel code; blocking/preemption and scheduler involvement are needed to run a different thread.

_Session: 20261211-060606-e6db5d_

## 2026-12-11T06:21:10Z

An ordinary function call changes the program counter and usually places a return address on the user stack, but caller and callee retain the same privilege. A system call uses a controlled CPU entry mechanism to elevate privilege and enter a fixed kernel entry point; user code cannot obtain kernel mode by an arbitrary jump. Pure user-space library functions such as strlen need no kernel entry, whereas write needs kernel mediation for protected files/devices and permission checks.

_Session: 20261211-060606-e6db5d_

## 2026-12-11T06:28:24Z

A hardware interrupt is asynchronous with the running instruction stream: a timer or device signals an event the current instruction did not request. At an instruction boundary, hardware and kernel entry code preserve interrupted state and enter a fixed kernel handler; return-from-interrupt can resume the same thread. Interrupts can arrive while already in kernel mode, and interrupt handling causes a context switch only if the scheduler separately selects another thread.

_Session: 20261211-060606-e6db5d_

## 2026-12-11T06:35:05Z

Exceptions are synchronous conditions caused by the current instruction, such as divide errors, invalid opcodes, privileged-instruction attempts, or page faults. The CPU enters a fixed kernel exception handler; the kernel may resolve and retry, report an error, or terminate the process. Key distinction: system call = deliberate and synchronous; exception = instruction-caused and synchronous; hardware interrupt = external and asynchronous. Ordinary function calls do not inherently change privilege.

_Session: 20261211-060606-e6db5d_

## 2026-12-11T06:41:05Z

Ordinary arithmetic executes directly in user mode; division is not inherently privileged. A real CPU divide exception occurs when hardware cannot complete the instruction normally, causing controlled kernel exception entry. This differs from a language-level exception: a runtime may raise and handle something like ZeroDivisionError entirely in user space, without a kernel transition. The kernel does not directly resume into a language try/except block; restarting an unchanged faulting divide would normally retrigger the exception.

_Session: 20261211-060606-e6db5d_

## 2026-12-11T06:46:43Z

System-call overhead can include controlled entry/return, state preservation, dispatch, validation, and user/kernel data copying; exact costs are architecture- and operation-dependent. Batching many small operations into fewer system calls reduces boundary crossings and repeated dispatch/validation, but does not remove actual I/O cost or guarantee proportional speedup. Blocking, device waits, and context switches may add cost but are not inherent to every call.

_Session: 20261211-060606-e6db5d_
