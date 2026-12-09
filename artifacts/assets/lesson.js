(() => {
  "use strict";

  const MERMAID_THEMES = {
    warm: {
      background: "#F7F1E1", primaryColor: "#F3DC93", primaryTextColor: "#2A2620",
      primaryBorderColor: "#2A2620", secondaryColor: "#C8DEEC", tertiaryColor: "#D5E4C6",
      mainBkg: "#F3DC93", secondBkg: "#C8DEEC", lineColor: "#57504A", arrowheadColor: "#57504A",
      edgeLabelBackground: "#F7F1E1", clusterBkg: "#F7F1E1", clusterBorder: "#57504A",
      actorBkg: "#F3DC93", actorBorder: "#2A2620", actorTextColor: "#2A2620",
      signalColor: "#57504A", signalTextColor: "#2A2620", noteBkgColor: "#D5E4C6",
      noteBorderColor: "#57504A", noteTextColor: "#2A2620", labelBoxBkgColor: "#C8DEEC",
      labelTextColor: "#2A2620", loopTextColor: "#2A2620", activationBkgColor: "#C8DEEC",
      activationBorderColor: "#57504A", darkMode: false
    },
    kraft: {
      background: "#DBC19B", primaryColor: "#E3BE6B", primaryTextColor: "#2E2418",
      primaryBorderColor: "#2E2418", secondaryColor: "#9FC0D4", tertiaryColor: "#AFC497",
      mainBkg: "#E3BE6B", secondBkg: "#9FC0D4", lineColor: "#4F3E2C", arrowheadColor: "#4F3E2C",
      edgeLabelBackground: "#DBC19B", clusterBkg: "#DBC19B", clusterBorder: "#4F3E2C",
      actorBkg: "#E3BE6B", actorBorder: "#2E2418", actorTextColor: "#2E2418",
      signalColor: "#4F3E2C", signalTextColor: "#2E2418", noteBkgColor: "#AFC497",
      noteBorderColor: "#4F3E2C", noteTextColor: "#2E2418", labelBoxBkgColor: "#9FC0D4",
      labelTextColor: "#2E2418", loopTextColor: "#2E2418", activationBkgColor: "#9FC0D4",
      activationBorderColor: "#4F3E2C", darkMode: false
    },
    night: {
      background: "#2D2721", primaryColor: "#4A3E20", primaryTextColor: "#EDE3D0",
      primaryBorderColor: "#EDE3D0", secondaryColor: "#26394A", tertiaryColor: "#2C3C2B",
      mainBkg: "#4A3E20", secondBkg: "#26394A", lineColor: "#C6BAA5", arrowheadColor: "#C6BAA5",
      edgeLabelBackground: "#2D2721", clusterBkg: "#2D2721", clusterBorder: "#C6BAA5",
      actorBkg: "#4A3E20", actorBorder: "#EDE3D0", actorTextColor: "#EDE3D0",
      signalColor: "#C6BAA5", signalTextColor: "#EDE3D0", noteBkgColor: "#2C3C2B",
      noteBorderColor: "#C6BAA5", noteTextColor: "#EDE3D0", labelBoxBkgColor: "#26394A",
      labelTextColor: "#EDE3D0", loopTextColor: "#EDE3D0", activationBkgColor: "#26394A",
      activationBorderColor: "#C6BAA5", darkMode: true
    }
  };
  const LESSON_THEMES = ["warm", "kraft", "night"];

  function currentTheme() {
    const theme = document.documentElement.dataset.lessonTheme;
    return LESSON_THEMES.includes(theme) ? theme : "warm";
  }

  function storeMermaidSource(element) {
    if (element.dataset.mermaidSource) return;
    const source = element.querySelector("pre")
      ? element.querySelector("pre").textContent
      : (element.dataset.graph || element.textContent || "");
    element.dataset.mermaidSource = source.trim();
  }

  function applyMermaidTheme() {
    if (!window.mermaid) return;
    const diagrams = [...document.querySelectorAll(".mermaid")];
    if (!diagrams.length) return;
    diagrams.forEach(storeMermaidSource);
    try {
      window.mermaid.initialize({
        startOnLoad: false,
        securityLevel: "strict",
        theme: "base",
        themeVariables: MERMAID_THEMES[currentTheme()],
        flowchart: { curve: "basis", htmlLabels: true, useMaxWidth: true },
        sequence: { useMaxWidth: true, mirrorActors: false },
        er: { useMaxWidth: true }
      });
      diagrams.forEach((element) => {
        element.textContent = element.dataset.mermaidSource;
        element.removeAttribute("data-processed");
      });
      window.mermaid.run({ querySelector: ".mermaid" });
    } catch (error) {
      // A failed re-render leaves the previous diagram rather than blanking the page.
    }
  }

  if (window.mermaid) {
    window.mermaid.initialize({
      startOnLoad: false,
      securityLevel: "strict",
      theme: "base",
      themeVariables: MERMAID_THEMES[currentTheme()],
      flowchart: { curve: "basis", htmlLabels: true, useMaxWidth: true },
      sequence: { useMaxWidth: true, mirrorActors: false },
      er: { useMaxWidth: true }
    });
  }

  document.querySelectorAll(".lesson-themes [data-theme-option]").forEach((button) => {
    button.addEventListener("click", () => {
      const theme = button.dataset.themeOption;
      if (!LESSON_THEMES.includes(theme)) return;
      document.documentElement.dataset.lessonTheme = theme;
      try { localStorage.setItem("cs-lesson-theme", theme); } catch { /* Storage may be restricted for local files. */ }
      document.querySelectorAll(".lesson-themes [data-theme-option]").forEach((option) => {
        option.setAttribute("aria-pressed", String(option === button));
      });
      applyMermaidTheme();
    });
  });
  document.querySelectorAll(".lesson-themes [data-theme-option]").forEach((option) => {
    option.setAttribute("aria-pressed", String(option.dataset.themeOption === currentTheme()));
  });

  if (window.hljs) window.hljs.highlightAll();

  if (window.mermaid) {
    applyMermaidTheme(); // Stores diagram sources first, so theme switches can re-render them.
  }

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
