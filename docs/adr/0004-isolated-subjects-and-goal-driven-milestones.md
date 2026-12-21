# Isolated Subjects and Goal-Driven Milestones

The system is decoupled from the four hardcoded CS Core subjects (`db`, `oop`, `os`, `cn`) and their global `Safe Target` rubric into isolated **Subjects** (e.g., *Databases*, *Python Prep*, *Rubik's Cube*), each owning its own curriculum tree, **Subject Goal**, **Mastery Milestones**, **Study Cadence**, sources, **Knowledge Packs**, **Visual Artifacts**, **Lesson Pages**, notes, flashcards, and session history. Hardcoded CS interview assumptions prevented using the workbench for non-interview or hobby skills.

## Considered Options

- **Keep CS Core hardcoded and add ad-hoc tags**: Rejected because unrelated subjects need separate progression bars, cadences, and coaching priorities without polluting urgent interview prep.

## Consequences

- The four existing CS Core subjects migrate as separate **Subjects** preserving their current Safe Target **Mastery Milestones** and learner history.
- `coach` maintains a single active **Recommendation Board** split into urgent **Subject Goal** priorities and gentle idle-subject nudges, updatable in place through conversation.
- The assessment agent retains the name `interview`, adapting its prompt and rubric framing from each **Subject**'s goal and profile.
