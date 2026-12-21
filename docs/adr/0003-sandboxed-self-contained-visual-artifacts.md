# Sandboxed Self-Contained Visual Artifacts

**Visual Artifacts** produced by `visualize` are stored as self-contained HTML/CSS/JS widgets (with a unique ID, description, and optional shared theme CSS imports) and rendered inside sandboxed `<iframe srcDoc>` containers rather than restricted to fixed JSON chart or Mermaid schemas. Interactive CS and skill explanations frequently need custom multi-state step-through animations that cannot be expressed cleanly in rigid declarative templates.

## Considered Options

- **Declarative Mermaid / JSON chart schema only**: Rejected because multi-state simulations (e.g., B-tree splits, state transitions, packet flows) need custom DOM/Canvas/SVG state logic.

## Consequences

- The same **Visual Artifact** ID embeds cleanly both inline inside a live React session pane and inside generated **Lesson Pages** for low-scoring or hard subtopics.
- Rendering inside sandboxed `<iframe srcDoc>` isolates untrusted/generated scripts from the main React application tree.
