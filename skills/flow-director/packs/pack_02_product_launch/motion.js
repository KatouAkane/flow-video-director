(function () {
  "use strict";

  var DEFAULT_FPS = 60;
  var DURATION_SEC = 10.0;
  var DEFAULT_ACCENT_HEX = "#38BDF8";
  var DEFAULT_SECONDARY_HEX = "#F59E0B";
  var HEX_COLOR_RE = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;
  var SCENES = [
    { id: "hero_frame", label: "Glass UI Hero", startSec: 0.0, endSec: 2.5 },
    { id: "feature_badges", label: "Selling Badges", startSec: 2.5, endSec: 5.2 },
    { id: "step_cards", label: "3-Step Pipeline", startSec: 5.2, endSec: 7.8 },
    { id: "github_outro", label: "GitHub Outro", startSec: 7.8, endSec: 10.0 }
  ];

  var DEFAULT_FEATURES = [
    { tag: "GATE 0", title: "事前积分报价熔断", desc: ">200 积分强制二次确认 · 零静默扣费" },
    { tag: "GATE 3", title: "Clean Base Patch", desc: "环带线性亮度对齐 + 升余弦羽化无损去水印" },
    { tag: "HARDWARE", title: "RTX 5070 · -t 256", desc: "8GB 显存分块防溢出 · NVENC 硬编极速直出" },
    { tag: "ECOSYSTEM", title: "双生态松耦合联动", desc: "音愿工坊 BPM 卡点 · 潮路文库锁脸直通壁纸" }
  ];

  var config = {
    badge: "OPEN SOURCE · MIT LICENSE · v0.1.0",
    headline: "Flow Video Director",
    subline: "零封号商业大片 × 4K 无缝动态壁纸全链路导演引擎",
    repoSlug: "flow-video-director",
    version: "v0.1.0",
    installCmd: ".\\sync-plugin.ps1; python -m unittest discover -s tests",
    accentHex: DEFAULT_ACCENT_HEX,
    secondaryHex: DEFAULT_SECONDARY_HEX,
    aspectRatio: "16:9",
    features: DEFAULT_FEATURES.map(function (item) { return Object.assign({}, item); })
  };

  const defaults = { ...config };

  var state = {
    frame: 0,
    fps: DEFAULT_FPS,
    renderMode: false,
    playing: false,
    rafId: 0,
    playStartMs: 0,
    playStartFrame: 0
  };

  var els = {
    body: document.body,
    badgeText: document.getElementById("badge-text"),
    heroTitle: document.getElementById("hero-title"),
    heroSubline: document.getElementById("hero-subline"),
    ghRepo: document.getElementById("gh-repo"),
    ghVersion: document.getElementById("gh-version"),
    ghSummary: document.getElementById("gh-summary"),
    ghCmd: document.getElementById("gh-cmd"),
    sceneHero: document.getElementById("scene-hero"),
    heroCopy: document.getElementById("hero-copy"),
    launchPill: document.getElementById("launch-pill"),
    glassWindow: document.getElementById("glass-window"),
    windowSheen: document.getElementById("window-sheen"),
    tlBar1: document.getElementById("tl-bar-1"),
    tlBar2: document.getElementById("tl-bar-2"),
    tlBar3: document.getElementById("tl-bar-3"),
    metricFps: document.getElementById("metric-fps"),
    metricMae: document.getElementById("metric-mae"),
    metricMit: document.getElementById("metric-mit"),
    badgeGrid: document.getElementById("badge-grid"),
    sellBadges: [0, 1, 2, 3].map(function (i) { return document.getElementById("sell-badge-" + i); }),
    sceneSteps: document.getElementById("scene-steps"),
    stepsHead: document.getElementById("steps-head"),
    stepsBeam: document.getElementById("steps-beam"),
    stepCards: [0, 1, 2].map(function (i) { return document.getElementById("step-card-" + i); }),
    sceneOutro: document.getElementById("scene-outro"),
    githubCard: document.getElementById("github-card"),
    outroSheen: document.getElementById("outro-sheen"),
    stageTc: document.getElementById("stage-tc"),
    slider: document.getElementById("frame-slider"),
    readout: document.getElementById("dock-readout"),
    btnPlay: document.getElementById("btn-play"),
    btnRender: document.getElementById("btn-render")
  };

  function clamp(v, min, max) {
    return v < min ? min : (v > max ? max : v);
  }

  function norm(t, start, end) {
    if (end <= start) return t >= end ? 1 : 0;
    return clamp((t - start) / (end - start), 0, 1);
  }

  function easeOutExpo(x) {
    return x >= 1 ? 1 : 1 - Math.pow(2, -10 * x);
  }

  function easeInOutCubic(x) {
    return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
  }

  function easeOutCubic(x) {
    return 1 - Math.pow(1 - x, 3);
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function pad2(n) {
    return String(Math.floor(n)).padStart(2, "0");
  }

  function sceneForTime(t) {
    for (var i = SCENES.length - 1; i >= 0; i--) {
      if (t >= SCENES[i].startSec) return SCENES[i].id;
    }
    return SCENES[0].id;
  }

  function sanitizeHexColor(value, fallback) {
    if (typeof value !== "string") return fallback;
    var trimmed = value.trim();
    return HEX_COLOR_RE.test(trimmed) ? trimmed.toUpperCase() : fallback;
  }

  function resolveFps(fps, allowInherit) {
    if (fps === undefined) {
      return allowInherit ? state.fps : DEFAULT_FPS;
    }
    if (fps === null || fps === "") {
      return DEFAULT_FPS;
    }
    var n = Number(fps);
    return (Number.isFinite(n) && n > 0) ? n : DEFAULT_FPS;
  }

  function normalizeFeatures(rawList) {
    var maxSlots = els.sellBadges.length;
    var normalized = [];
    for (var i = 0; i < rawList.length && normalized.length < maxSlots; i++) {
      var incoming = rawList[i];
      var defaultTag = "0" + (normalized.length + 1);
      if (typeof incoming === "string" && incoming.trim()) {
        normalized.push({ tag: defaultTag, title: incoming.trim(), desc: "" });
      } else if (incoming && typeof incoming === "object") {
        var hasTag = typeof incoming.tag === "string" && incoming.tag.trim();
        var hasTitle = typeof incoming.title === "string" && incoming.title.trim();
        var hasDesc = typeof incoming.desc === "string" && incoming.desc.trim();
        if (hasTag || hasTitle || hasDesc) {
          normalized.push({
            tag: hasTag ? incoming.tag.trim() : defaultTag,
            title: hasTitle ? incoming.title.trim() : "",
            desc: hasDesc ? incoming.desc.trim() : ""
          });
        }
      }
    }
    return normalized;
  }

  function applyConfigToDom() {
    els.badgeText.textContent = config.badge;
    els.heroTitle.textContent = config.headline;
    els.heroSubline.textContent = config.subline;
    els.ghRepo.textContent = config.repoSlug;
    els.ghVersion.textContent = config.version;
    els.ghSummary.textContent = config.subline;
    els.ghCmd.textContent = config.installCmd;
    config.accentHex = sanitizeHexColor(config.accentHex, DEFAULT_ACCENT_HEX);
    config.secondaryHex = sanitizeHexColor(config.secondaryHex, DEFAULT_SECONDARY_HEX);
    document.documentElement.style.setProperty("--accent", config.accentHex);
    document.documentElement.style.setProperty("--secondary", config.secondaryHex);
    els.body.dataset.aspect = config.aspectRatio;
    var activeCount = Math.min(config.features.length, els.sellBadges.length);
    if (els.badgeGrid) {
      els.badgeGrid.dataset.count = String(activeCount);
    }
    els.sellBadges.forEach(function (card, idx) {
      if (!card) return;
      var item = idx < activeCount ? config.features[idx] : null;
      var tagEl = card.querySelector(".sell-tag");
      var titleEl = card.querySelector(".sell-title");
      var descEl = card.querySelector(".sell-desc");
      if (!item) {
        card.hidden = true;
        card.setAttribute("aria-hidden", "true");
        card.style.display = "none";
        card.style.opacity = "0";
        card.style.transform = "none";
        if (tagEl) tagEl.textContent = "";
        if (titleEl) titleEl.textContent = "";
        if (descEl) descEl.textContent = "";
        return;
      }
      card.hidden = false;
      card.removeAttribute("aria-hidden");
      card.style.display = "";
      if (tagEl) {
        tagEl.textContent = item.tag || "";
        tagEl.style.display = item.tag ? "" : "none";
      }
      if (titleEl) titleEl.textContent = item.title || "";
      if (descEl) {
        descEl.textContent = item.desc || "";
        descEl.style.display = item.desc ? "" : "none";
      }
    });
    document.querySelectorAll("[data-aspect-btn]").forEach(function (btn) {
      btn.classList.toggle("is-active", btn.getAttribute("data-aspect-btn") === config.aspectRatio);
    });
  }

  function renderAt(frame, fps) {
    var safeFps = resolveFps(fps, false);
    var totalFrames = Math.round(DURATION_SEC * safeFps);
    var clampedFrame = clamp(Math.round(Number(frame) || 0), 0, totalFrames);
    var t = clamp(clampedFrame / safeFps, 0, DURATION_SEC);
    var progress = t / DURATION_SEC;
    var sceneId = sceneForTime(t);

    state.frame = clampedFrame;
    state.fps = safeFps;

    // Scene Weights
    var heroExit = easeInOutCubic(norm(t, 4.95, 5.45));
    var stepsIn = easeInOutCubic(norm(t, 5.15, 5.65));
    var stepsExit = easeInOutCubic(norm(t, 7.55, 8.05));
    var outroIn = easeInOutCubic(norm(t, 7.75, 8.35));

    // Scene 1: Hero Copy & 3D Glassmorphic Window (0.0s - 2.5s)
    var copyIn = easeOutExpo(norm(t, 0.08, 0.95));
    var winIn = easeOutExpo(norm(t, 0.28, 1.45));
    var badgesPhase = easeInOutCubic(norm(t, 2.45, 3.05));

    els.sceneHero.style.opacity = (1 - heroExit).toFixed(4);
    const lift = config.aspectRatio === "9:16" ? badgesPhase * 1.5 : 0;
    els.heroCopy.style.translate = "0 " + (-lift).toFixed(3) + "cqh";
    els.heroCopy.style.opacity = copyIn.toFixed(4);
    els.heroCopy.style.transform = "translate3d(0," + lerp(20, 0, copyIn).toFixed(2) + "px,0)";

    var winPitch = lerp(14, 0, winIn);
    var winScale = lerp(0.92, 1.0, winIn) * lerp(1.0, 0.92, badgesPhase);
    var winOpacity = winIn * lerp(1.0, 0.08, badgesPhase);
    els.glassWindow.style.opacity = winOpacity.toFixed(4);
    els.glassWindow.style.filter = badgesPhase > 0.05 ? "blur(" + (badgesPhase * 5).toFixed(2) + "px)" : "none";
    els.glassWindow.style.transform = "rotateX(" + winPitch.toFixed(2) + "deg) scale(" + winScale.toFixed(4) + ")";

    // Timeline bars & deterministic KPI counters inside glass window
    els.tlBar1.style.transform = "scaleX(" + easeOutCubic(norm(t, 0.65, 2.15)).toFixed(4) + ")";
    els.tlBar2.style.transform = "scaleX(" + easeOutCubic(norm(t, 0.9, 2.35)).toFixed(4) + ")";
    els.tlBar3.style.transform = "scaleX(" + easeOutCubic(norm(t, 1.15, 2.55)).toFixed(4) + ")";

    var kpiT = easeOutCubic(norm(t, 0.55, 1.95));
    var fpsVal = Math.round(lerp(24, safeFps, kpiT));
    var maeVal = lerp(2.8, 0.08, kpiT).toFixed(2);
    var mitVal = Math.round(lerp(0, 100, kpiT));
    els.metricFps.textContent = "4K " + fpsVal + "fps";
    els.metricMae.textContent = maeVal;
    els.metricMit.textContent = mitVal + "% MIT";

    var wSheen = norm(t, 1.05, 2.15);
    els.windowSheen.style.left = lerp(-45, 145, easeInOutCubic(wSheen)).toFixed(2) + "%";
    els.windowSheen.style.opacity = (wSheen > 0 && wSheen < 1 ? Math.sin(wSheen * Math.PI) * 0.85 : 0).toFixed(4);

    // Scene 2: High-Contrast Selling Badges (2.5s - 5.2s)
    var activeCount = Math.min(config.features.length, els.sellBadges.length);
    els.sellBadges.forEach(function (card, idx) {
      if (!card) return;
      if (idx >= activeCount) {
        card.hidden = true;
        card.style.display = "none";
        card.style.opacity = "0";
        card.style.transform = "none";
        return;
      }
      var start = 2.65 + idx * 0.28;
      var enter = easeOutExpo(norm(t, start, start + 0.65));
      var alpha = enter * (1 - heroExit);
      card.style.opacity = alpha.toFixed(4);
      card.style.transform = "translate3d(0," + lerp(24, 0, enter).toFixed(2) + "px,0) scale(" + lerp(0.95, 1, enter).toFixed(4) + ")";
    });

    // Scene 3: 3-Step Feature Cards & Glowing Connector Beam (5.2s - 7.8s)
    var stepsAlpha = stepsIn * (1 - stepsExit);
    els.sceneSteps.style.opacity = stepsAlpha.toFixed(4);
    els.stepsHead.style.transform = "translate3d(0," + lerp(16, 0, stepsIn).toFixed(2) + "px,0)";

    var beamProgress = easeInOutCubic(norm(t, 5.45, 7.25));
    els.stepsBeam.style.transform = "scaleX(" + beamProgress.toFixed(4) + ")";

    els.stepCards.forEach(function (card, idx) {
      var s = 5.35 + idx * 0.35;
      var cIn = easeOutExpo(norm(t, s, s + 0.65));
      card.style.opacity = cIn.toFixed(4);
      card.style.transform = "translate3d(0," + lerp(28, 0, cIn).toFixed(2) + "px,0)";
      var lit = beamProgress >= (idx * 0.32 + 0.12);
      card.classList.toggle("is-lit", lit);
    });

    // Scene 4: GitHub Outro (7.8s - 10.0s)
    els.sceneOutro.style.opacity = outroIn.toFixed(4);
    var cardLift = easeOutExpo(norm(t, 7.85, 8.75));
    els.githubCard.style.transform = "translate3d(0," + lerp(28, 0, cardLift).toFixed(2) + "px,0) scale(" + lerp(0.95, 1, cardLift).toFixed(4) + ")";
    var oSheen = norm(t, 8.55, 9.75);
    els.outroSheen.style.left = lerp(-40, 145, easeInOutCubic(oSheen)).toFixed(2) + "%";
    els.outroSheen.style.opacity = (oSheen > 0 && oSheen < 1 ? Math.sin(oSheen * Math.PI) * 0.8 : 0).toFixed(4);

    // Timecode & Preview Dock
    var sec = Math.floor(clampedFrame / safeFps);
    var ff = Math.floor(clampedFrame % safeFps);
    els.stageTc.textContent = "00:" + pad2(Math.floor(sec / 60)) + ":" + pad2(sec % 60) + ":" + pad2(ff) + " · " + safeFps + "FPS";

    updateDeck(clampedFrame, totalFrames, safeFps, sceneId);

    return {
      frame: clampedFrame,
      fps: safeFps,
      timeSec: Number(t.toFixed(4)),
      progress: Number(progress.toFixed(4)),
      sceneId: sceneId,
      durationSec: DURATION_SEC
    };
  }

  function stopPlayback() {
    state.playing = false;
    if (state.rafId) {
      cancelAnimationFrame(state.rafId);
      state.rafId = 0;
    }
    els.btnPlay.setAttribute("aria-pressed", "false");
  }

  function tickPlay(nowMs) {
    if (!state.playing) return;
    var elapsedSec = (nowMs - state.playStartMs) / 1000;
    var totalFrames = Math.round(DURATION_SEC * state.fps);
    var nextFrame = Math.floor(state.playStartFrame + elapsedSec * state.fps) % totalFrames;
    renderAt(nextFrame, state.fps);
    state.rafId = requestAnimationFrame(tickPlay);
  }

  // Deterministic Public API
  window.__seekFrame = function (frame, fps) {
    stopPlayback();
    return renderAt(frame, resolveFps(fps, true));
  };

  window.__configure = function (nextConfig) {
    if (nextConfig && typeof nextConfig === "object") {
      Object.keys(config).forEach(function (key) {
        if (key === "accentHex") {
          config.accentHex = sanitizeHexColor(nextConfig.accentHex, config.accentHex);
        } else if (key === "secondaryHex") {
          config.secondaryHex = sanitizeHexColor(nextConfig.secondaryHex, config.secondaryHex);
        } else if (key === "features") {
          if (Array.isArray(nextConfig.features)) {
            config.features = normalizeFeatures(nextConfig.features);
          }
        } else if (typeof nextConfig[key] === "string" && nextConfig[key].trim()) {
          config[key] = nextConfig[key].trim();
        }
      });
      if (["16:9", "9:16", "1:1"].indexOf(config.aspectRatio) === -1) {
        config.aspectRatio = "16:9";
      }
      applyConfigToDom();
      syncFields();
      renderAt(state.frame, state.fps);
    }
    return Object.assign({}, config, {
      features: config.features.map(function (item) { return Object.assign({}, item); })
    });
  };

  window.__setRenderMode = function (enabled) {
    state.renderMode = Boolean(enabled);
    els.body.dataset.render = state.renderMode ? "1" : "0";
    if (els.btnRender) els.btnRender.classList.toggle("is-active", state.renderMode);
    return state.renderMode;
  };

  window.__getTimelineMeta = function () {
    return {
      packId: "pack_02_product_launch",
      version: "0.1.0",
      license: "MIT",
      defaultFps: DEFAULT_FPS,
      durationSec: DURATION_SEC,
      totalFrames: Math.round(DURATION_SEC * state.fps),
      aspectRatio: config.aspectRatio,
      scenes: SCENES.slice()
    };
  };

  // Frame-accurate preview. Scene boundaries follow the current frame rate.
  const byId = id => document.getElementById(id);
  const step = delta => window.__seekFrame(clamp(state.frame + delta, 0, Math.round(DURATION_SEC * state.fps) - 1));
  const sceneButtons = SCENES.map((scene, index) => {
    const button = document.createElement("button");
    const label = document.createElement("span");
    label.textContent = pad2(index + 1) + "  " + scene.label;
    button.append(label);
    button.style.width = ((scene.endSec - scene.startSec) / DURATION_SEC * 100) + "%";
    button.title = scene.label + " · " + scene.startSec.toFixed(2) + "s";
    button.onclick = () => window.__seekFrame(Math.round(scene.startSec * state.fps));
    byId("scenes").append(button);
    return button;
  });

  function updateDeck(frame, total, fps, scene) {
    els.slider.max = total - 1;
    els.slider.value = frame;
    els.slider.style.setProperty("--progress", (100 * frame / total) + "%");
    const seconds = Math.floor(frame / fps);
    byId("dock-tc").textContent = "00:" + pad2(seconds / 60) + ":" + pad2(seconds % 60) + ":" + pad2(frame % fps);
    els.readout.textContent = String(frame).padStart(3, "0") + "/" + total + " · " + fps + " FPS";
    sceneButtons.forEach((btn, index) => btn.classList.toggle("is-active", scene === SCENES[index].id));
  }

  els.slider.oninput = () => window.__seekFrame(Number(els.slider.value));
  byId("step-back").onclick = () => step(-1);
  byId("step-next").onclick = () => step(1);
  els.btnPlay.onclick = () => {
    if (state.playing) return stopPlayback();
    state.playing = true;
    state.playStartMs = performance.now();
    state.playStartFrame = state.frame >= Math.round(DURATION_SEC * state.fps) - 1 ? 0 : state.frame;
    els.btnPlay.setAttribute("aria-pressed", "true");
    state.rafId = requestAnimationFrame(tickPlay);
  };
  document.querySelectorAll("[data-aspect-btn]").forEach(btn => {
    btn.onclick = () => window.__configure({ aspectRatio: btn.dataset.aspectBtn });
  });
  if (els.btnGuide) {
    els.btnGuide.classList.add("is-active");
    els.btnGuide.onclick = () => {
      els.body.dataset.guide = els.body.dataset.guide === "1" ? "0" : "1";
      els.btnGuide.classList.toggle("is-active", els.body.dataset.guide === "1");
    };
  }
  els.btnRender.onclick = () => window.__setRenderMode(true);
  const drawer = byId("typography");
  const edit = byId("btn-edit");
  edit.onclick = () => {
    const open = drawer.classList.toggle("is-open");
    edit.setAttribute("aria-expanded", String(open));
    drawer.inert = !open;
    if (open) syncFields();
  };
  document.addEventListener("keydown", event => {
    if (event.code === "Escape") {
      if (state.renderMode) window.__setRenderMode(false);
      else if (!drawer.inert) { edit.click(); edit.focus(); }
      return;
    }
    if (event.altKey || event.ctrlKey || event.metaKey || event.isComposing ||
        event.target.matches("input[type=text],textarea,summary")) return;
    if (event.code === "Space") {
      event.preventDefault();
      if (!event.repeat) els.btnPlay.click();
    } else if (event.code === "ArrowLeft" || event.code === "ArrowRight") {
      event.preventDefault();
      step(event.code === "ArrowLeft" ? -1 : 1);
    }
  });

  // Only validated colours enter the CSS custom properties.
  const presets = ["#F59E0B", "#38BDF8", "#10B981", "#FB7185", "#F4F4F5"];
  document.querySelectorAll("[data-color]").forEach(group => {
    const key = group.dataset.color;
    const field = document.createElement("input");
    field.type = "text";
    field.pattern = "#[0-9A-Fa-f]{6}";
    field.required = true;
    field.dataset.key = key;
    field.spellcheck = false;
    field.title = group.textContent + " · #RRGGBB";
    field.setAttribute("aria-label", field.title);
    presets.forEach(hex => {
      const chip = document.createElement("button");
      chip.style.backgroundColor = hex;
      chip.title = hex;
      chip.setAttribute("aria-label", group.textContent + " " + hex);
      chip.onclick = () => window.__configure({ [key]: hex });
      group.append(chip);
    });
    group.append(field);
  });
  const featureFields = els.sellBadges.map((_, index) => {
    const row = document.createElement("div");
    row.className = "fields";
    byId("feature-fields").append(row);
    const inputs = {};
    for (const [key, name] of Object.entries({ tag: "标签", title: "标题", desc: "说明" })) {
      const label = document.createElement("label");
      label.textContent = pad2(index + 1) + " " + name;
      const input = document.createElement("input");
      input.type = "text";
      input.dataset.feature = key;
      input.oninput = () => {
        const features = config.features.slice();
        while (features.length < index) features.push(DEFAULT_FEATURES[features.length]);
        features[index] = { ...features[index], [key]: input.value };
        window.__configure({ features });
      };
      input.onblur = syncFields;
      inputs[key] = input;
      label.append(input);
      row.append(label);
    }
    return inputs;
  });
  byId("btn-reset").onclick = () => window.__configure({ ...defaults, aspectRatio: config.aspectRatio });

  const fields = document.querySelectorAll("[data-key]");
  function syncFields() {
    featureFields.forEach((inputs, index) => {
      for (const [key, input] of Object.entries(inputs)) {
        if (input !== document.activeElement) input.value = config.features[index]?.[key] || "";
      }
    });
    fields.forEach(field => {
      const key = field.dataset.key;
      let value = config[key];
      if (key.endsWith("Hex")) {
        if (value.length === 4) value = "#" + value.slice(1).split("").map(c => c + c).join("");
        field.parentElement.querySelectorAll("button").forEach(chip => {
          chip.setAttribute("aria-pressed", String(chip.title === value));
        });
      }
      if (field !== document.activeElement) field.value = value;
    });
  }
  fields.forEach(field => {
    field.oninput = () => {
      if (field.validity.valid) window.__configure({ [field.dataset.key]: field.value });
    };
    field.onblur = syncFields;
  });

  const copyButton = byId("btn-copy");
  const copyLabel = copyButton.querySelector("span");
  const copySource = byId("copy-source");
  let resetCopy;
  copyButton.onclick = async () => {
    const json = JSON.stringify(window.__configure(), null, 2);
    copySource.hidden = true;
    try {
      await navigator.clipboard.writeText(json);
      copyLabel.textContent = "已复制配置";
    } catch {
      copySource.hidden = false;
      copySource.value = json;
      copySource.select();
      copyLabel.textContent = "已选中，请按 Ctrl+C";
    }
    clearTimeout(resetCopy);
    resetCopy = setTimeout(() => { copyLabel.textContent = "复制 Typography JSON"; }, 2200);
  };

  // URL Query Bootstrap (?aspect=16:9&render=1&frame=75&fps=60)
  var params = new URLSearchParams(window.location.search);
  var urlCfg = {};
  if (params.get("aspect")) urlCfg.aspectRatio = params.get("aspect");
  if (params.get("headline")) urlCfg.headline = params.get("headline");
  if (params.get("subline")) urlCfg.subline = params.get("subline");
  if (params.get("repo")) urlCfg.repoSlug = params.get("repo");
  if (params.get("version")) urlCfg.version = params.get("version");
  if (params.get("accent")) urlCfg.accentHex = params.get("accent");
  if (params.get("secondary")) urlCfg.secondaryHex = params.get("secondary");
  applyConfigToDom();
  syncFields();
  if (Object.keys(urlCfg).length) window.__configure(urlCfg);
  if (params.get("render") === "1") window.__setRenderMode(true);
  var initFps = resolveFps(params.has("fps") ? params.get("fps") : undefined, false);
  var initFrame = params.has("frame") ? Number(params.get("frame")) : 80;
  renderAt(initFrame, initFps);
})();
