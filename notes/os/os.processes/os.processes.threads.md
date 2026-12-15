# Processes versus threads

Sources: OSTEP, GFG-OS-QUESTIONS, INFOSYS-DSE-2022

## 2026-12-15T16:31:12Z

Process = protection/resource boundary (own address space, page tables, open files, PID). Thread = execution boundary (own stack, registers/PC/SP, shared address space+files). Threads=unit of scheduling; lighter creation/switch; shared-memory communication needs synchronization; no failure isolation across threads. Use processes for untrusted/isolated workloads, threads for shared-data concurrent work.

_Session: 20261215-160529-4d8d6a_
