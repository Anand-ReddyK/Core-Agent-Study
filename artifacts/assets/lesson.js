(() => {
  "use strict";
  if (window.mermaid) {
    window.mermaid.initialize({ startOnLoad: true, securityLevel: "strict", theme: "dark" });
  }
  if (window.hljs) window.hljs.highlightAll();
  document.querySelectorAll("[data-sequence]").forEach((sequence) => {
    const steps = [...sequence.querySelectorAll("[data-step]")];
    const previous = sequence.querySelector("[data-previous]");
    const next = sequence.querySelector("[data-next]");
    const position = sequence.querySelector("[data-position]");
    let index = 0;
    function show(nextIndex) {
      index = Math.max(0, Math.min(steps.length - 1, nextIndex));
      steps.forEach((step, stepIndex) => { step.hidden = stepIndex !== index; });
      if (position) position.textContent = `${index + 1} / ${steps.length}`;
      if (previous) previous.disabled = index === 0;
      if (next) next.disabled = index === steps.length - 1;
    }
    previous?.addEventListener("click", () => show(index - 1));
    next?.addEventListener("click", () => show(index + 1));
    show(0);
  });
})();
