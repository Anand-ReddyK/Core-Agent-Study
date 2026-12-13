# Abstraction versus encapsulation

Sources: ORACLE-JAVA-OOP, TCS-PRIME-2024

## 2026-12-13T05:42:44Z

Encapsulation protects the inside (private state; every mutation goes through methods that enforce invariants). Abstraction chooses what the outside sees (the public method set, named in caller terms, with the how left out). They are independent axes, so 'encapsulated, therefore well abstracted' does not follow.

_Session: 20261213-052650-56b0f4_

## 2026-12-13T05:42:44Z

Hide how and why; never hide the contract. withdraw(double) throws Exception hides the failure mode; boolean withdraw(double) or a named checked exception makes 'it can fail, and here is how it reports' part of the interface.

_Session: 20261213-052650-56b0f4_

## 2026-12-13T05:42:44Z

Leaky abstraction: a public signature exposes the implementation mechanism (Connection, ResultSet, SQL strings, file handles, internal arrays), so callers depend on how it is built. UserRepository.getConnection()/runQuery(String) leak; findById(int)/save(User) do not. Swapping PostgreSQL for an in-memory Map then forces edits at every caller that wrote SQL or caught SQLException.

_Session: 20261213-052650-56b0f4_

## 2026-12-13T06:00:13Z

Policy belongs inside the class, mechanism is never a public method. Rotation is policy (size/date threshold) passed as constructor config: new FileLogger(dir, maxBytes). Callers state what they want; the class decides how. If an operator must force it, expose a domain operation (flush/close), not rotateFile().

_Session: 20261213-052650-56b0f4_

## 2026-12-13T06:00:13Z

protected is not a hiding level: it exposes internals to every subclass author, who then depend on them (fragile base class). Give subclasses a narrow documented hook, never field access.

_Session: 20261213-052650-56b0f4_

## 2026-12-13T06:00:13Z

Prefer domain-level measurements over mechanism-level ones: getBytesWritten() measures the file, a record count survives moving to a network log service. Minimality: a method earns a place in the interface only if a current caller needs it - log writers never read, so split Logger (write) from LogReader (read).

_Session: 20261213-052650-56b0f4_

## 2026-12-13T06:13:14Z

Retry ownership and idempotency: if a service class retries internally, callers must be told not to retry again and the contract must state how final failure is reported (throws OrderPlacementException). Retries need an idempotency key - the order's own id - so a redelivered order is placed once.

_Session: 20261213-052650-56b0f4_
