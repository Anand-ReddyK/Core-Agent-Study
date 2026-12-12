# Encapsulation and access control

Sources: ORACLE-JAVA-OOP, TCS-PRIME-2024

## 2026-12-12T17:25:54Z

Encapsulation = bundle state with the behaviour that maintains it; expose only that behaviour. Public fields let any caller write invalid state (balance < 0) and scatter the validity check across every write site. Fix: private fields + methods (deposit/withdraw) that enforce the rules in one place.

_Session: 20261212-171939-5cdf1a_

## 2026-12-12T17:32:31Z

Public fields create coupling: every call site depends on the field's name, type and meaning. Requirement changes (store balance in paise, audit-log every change, add overdraft limit) then touch every call site and a missed site is a silent bug. With private state + deposit/withdraw, all three changes stay inside one class and callers do not change.

_Session: 20261212-171939-5cdf1a_

## 2026-12-12T17:38:34Z

Access levels: private = same class only; package-private (no modifier) = same package; protected = same package plus subclasses in other packages; public = everywhere. Default choice for fields is private; protected exists for subclasses, not convenience.

_Session: 20261212-171939-5cdf1a_

## 2026-12-12T17:44:58Z

Getters/setters alone are not encapsulation. A pass-through setBalance() is a public field with extra steps; expose deposit/withdraw instead. A getter that returns a reference to a mutable internal object (List, Date) leaks the private state: the caller mutates it directly. Return an unmodifiable view or a copy. The rule is mutable vs immutable, not object vs primitive: a double, String or immutable value object is safe to return.

_Session: 20261212-171939-5cdf1a_

## 2026-12-12T18:01:59Z

Repairing a leaky design: private fields alone are not enough - every state change must go through a method that checks the invariant and refuses transitions that would break it (reset() on a non-empty table throws; add() takes the PID from nextPid and rejects null or already-terminated processes; removal goes through terminate(pid) so a running process cannot vanish).

_Session: 20261212-171939-5cdf1a_
