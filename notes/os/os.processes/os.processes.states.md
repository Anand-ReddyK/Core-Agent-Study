# Processes, PCB, and process states

Sources: OSTEP, GFG-OS-QUESTIONS

## 2026-12-15T04:33:45Z

Program = passive executable code; process = active program instance with execution state and OS-managed resources. The PCB is a kernel data structure holding identity/state, saved CPU context (PC, registers, stack pointer), scheduling/accounting, and memory/open-file/I/O information.

_Session: 20261215-042850-b2f495_

## 2026-12-15T04:33:45Z

Ready needs a CPU; running is executing; blocked awaits an event. Preemption: running→ready. Wait for I/O: running→blocked. Event completion: blocked→ready. Scheduler dispatch: ready→running.

_Session: 20261215-042850-b2f495_
