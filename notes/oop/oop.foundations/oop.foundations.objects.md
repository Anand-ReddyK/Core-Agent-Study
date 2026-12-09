# Objects, classes, state, behaviour, and identity

Sources: ORACLE-JAVA-OOP, GFG-OOP-QUESTIONS

## 2026-12-09T18:23:54Z

State is per-object field values; behaviour (methods) is defined once in the class and shared — calls run on the single method with this bound to the receiver. Identity: == and default equals() compare references; override equals() for value-equality. Assignment (b = a) copies the reference, never the object.

_Session: 20261209-180655-ead0d1_

## 2026-12-09T18:33:52Z

Design rule: store only non-derivable state (compute totals from fields to avoid drift). Cart-level facts (quantity) belong to the cart (Map<Item,Integer>), not inside Item. Identity semantics: entities (ShoppingCart, BankAccount) keep reference identity; value objects (Money, Money amounts) override equals/hashCode for value-equality.

_Session: 20261209-180655-ead0d1_
