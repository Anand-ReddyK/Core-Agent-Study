(() => {
  "use strict";

  if (window.mermaid) {
    window.mermaid.initialize({
      startOnLoad: true,
      securityLevel: "strict",
      theme: "base",
      darkMode: false,
      themeVariables: {
        fontFamily: "Kalam, Segoe Print, cursive",
        fontSize: "18px",
        background: "#FAFAF5",
        primaryColor: "#F8E7A7",
        primaryTextColor: "#292524",
        primaryBorderColor: "#292524",
        secondaryColor: "#DCEAF4",
        tertiaryColor: "#DFEBD9",
        mainBkg: "#F8E7A7",
        secondBkg: "#DCEAF4",
        lineColor: "#57504A",
        arrowheadColor: "#57504A",
        edgeLabelBackground: "#FAFAF5",
        clusterBkg: "#FFFDF6",
        clusterBorder: "#57504A",
        actorBkg: "#F8E7A7",
        actorBorder: "#292524",
        actorTextColor: "#292524",
        signalColor: "#57504A",
        signalTextColor: "#292524",
        noteBkgColor: "#DFEBD9",
        noteBorderColor: "#57504A",
        noteTextColor: "#292524",
        labelBoxBkgColor: "#DCEAF4",
        labelTextColor: "#292524",
        loopTextColor: "#292524",
        activationBkgColor: "#DCEAF4",
        activationBorderColor: "#57504A"
      },
      flowchart: { curve: "basis", htmlLabels: true, useMaxWidth: true },
      sequence: { useMaxWidth: true, mirrorActors: false },
      er: { useMaxWidth: true }
    });
  }

  if (window.hljs) window.hljs.highlightAll();

  document.querySelectorAll("[data-sequence]").forEach((sequence, sequenceIndex) => {
    const steps = [...sequence.querySelectorAll("[data-step]")];
    const previous = sequence.querySelector("[data-previous]");
    const next = sequence.querySelector("[data-next]");
    const position = sequence.querySelector("[data-position]");
    const stage = sequence.querySelector(".sequence-stage");
    if (stage) {
      stage.id = stage.id || `sequence-stage-${sequenceIndex + 1}`;
      previous?.setAttribute("aria-controls", stage.id);
      next?.setAttribute("aria-controls", stage.id);
    }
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
