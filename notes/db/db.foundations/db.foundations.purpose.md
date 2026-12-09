# DBMS purpose and advantages

Sources: POSTGRES-TUTORIAL, GFG-DBMS-QUESTIONS

## 2026-12-09T13:18:52Z

DBMS purpose: shared, structured data management replacing ad-hoc files. Advantages: concurrency control (locking prevents lost updates), schema + constraints (types, foreign keys) enforced centrally, transactions give atomicity + durability (crash recovery via log), single source of truth vs redundant copies, per-table/column access control, declarative SQL.

_Session: 20261209-130750-115870_

## 2026-12-09T13:41:53Z

Bank transfer A->B is one transaction: atomicity = all-or-nothing across both writes (can't deduct A without crediting B), durability = survives crash via log. Concurrency control fixes lost updates; atomicity/durability fix crash loss. Audit value of a DBMS = access control (per role), integrity constraints (CHECK balance >= 0), and the write-ahead log as a chronological audit trail — not query speed.

_Session: 20261209-130750-115870_
