# Relational model and terminology

Sources: POSTGRES-TUTORIAL, GFG-DBMS-QUESTIONS

## 2026-12-12T05:46:13Z

Relational terms: row=tuple, column=attribute, table=relation (SQL: table), header=relation schema, type=domain. Degree=number of attributes; cardinality=number of tuples. Constraints (NOT NULL, UNIQUE, PRIMARY KEY) sit on top of the domain.

_Session: 20261212-054029-ac9af7_

## 2026-12-12T06:07:56Z

NULL means unknown/missing, not a value. Comparisons with NULL (= NULL, <> NULL) are UNKNOWN, so WHERE returns no rows. Use IS NULL / IS NOT NULL. PRIMARY KEY requires unique and NOT NULL; UNIQUE alone allows NULLs.

_Session: 20261212-054029-ac9af7_
