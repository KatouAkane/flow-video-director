(function () {
  "use strict";

  var DEFAULT_FPS = 60;
  var DURATION_SEC = 10.0;
  var SCENES = [
    { id: "hero_frame", label: "Glass UI Hero", startSec: 0.0, endSec: 2.5 },
    { id: "feature_badges", label: "Selling Badges", startSec: 2.5, endSec: 5.2 },
    { id: "step_cards", label: "3-Step Pipeline", startSec: 5.2, endSec: 7.8 },
    { id: "github_outro", label: "GitHub Launch Outro", startSec: 7.8, endSec: 10.0 }
  ];

  var config = {
    badge: "OPEN SOURCE · MIT LICENSE · v0.1.0",
    headline: "Flow Video Director",
    subline: "零封号商业大片 × 4K 无缝动态壁纸全链路导演引擎",
    repoSlug: "flow-video-director",
    version: "v0.1.0",
    installCmd: ".\\sync-plugin.ps1; python -m unittest discover -s tests",
    accentHex: "#38BDF8",
    secondaryHex: "#F59E0B",
    aspectRatio: "16:9"
  };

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

  function applyConfigToDom() {
    els.badgeText.textContent = config.badge;
    els.heroTitle.textContent = config.headline;
    els.heroSubline.textContent = config.subline;
    els.ghRepo.textContent = config.repoSlug;
    els.ghVersion.textContent = config.version;
    els.ghSummary.textContent = config.subline;
    els.ghCmd.textContent = config.installCmd;
    document.documentElement.style.setProperty("--accent", config.accentHex);
    document.documentElement.style.setProperty("--secondary", config.secondaryHex);
    els.body.dataset.aspect = config.aspectRatio;
    document.querySelectorAll("[data-aspect-btn]").forEach(function (btn) {
      btn.classList.toggle("is-active", btn.getAttribute("data-aspect-btn") === config.aspectRatio);
    });
  }

  function renderAt(frame, fps) {
    var safeFps = Number(fps) > 0 ? Number(fps) : DEFAULT_FPS;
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
    els.sellBadges.forEach(function (card, idx) {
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

    // Scene 4: GitHub Launch Outro (7.8s - 10.0s)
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

    if (els.slider) {
      els.slider.max = String(totalFrames);
      els.slider.value = String(clampedFrame);
    }
    if (els.readout) {
      els.readout.textContent = "F " + String(clampedFrame).padStart(3, "0") + "/" + totalFrames +
        " · " + t.toFixed(2) + "s · " + sceneId;
    }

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
    if (els.btnPlay) els.btnPlay.textContent = "▶ 预览";
  }

  function tickPlay(nowMs) {
    if (!state.playing) return;
    var elapsedSec = (nowMs - state.playStartMs) / 1000;
    var totalFrames = Math.round(DURATION_SEC * state.fps);
    var nextFrame = Math.floor(state.playStartFrame + elapsedSec * state.fps) % (totalFrames + 1);
    renderAt(nextFrame, state.fps);
    state.rafId = requestAnimationFrame(tickPlay);
  }

  // Deterministic Public API
  window.__seekFrame = function (frame, fps) {
    stopPlayback();
    return renderAt(frame, fps || state.fps);
  };

  window.__configure = function (nextConfig) {
    if (nextConfig && typeof nextConfig === "object") {
      Object.keys(config).forEach(function (key) {
        if (typeof nextConfig[key] === "string" && nextConfig[key].trim()) {
          config[key] = nextConfig[key].trim();
        }
      });
      if (["16:9", "9:16", "1:1"].indexOf(config.aspectRatio) === -1) {
        config.aspectRatio = "16:9";
      }
      applyConfigToDom();
      renderAt(state.frame, state.fps);
    }
    return Object.assign({}, config);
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

  // Preview Dock Events
  if (els.btnPlay) {
    els.btnPlay.addEventListener("click", function () {
      if (state.playing) {
        stopPlayback();
      } else {
        state.playing = true;
        state.playStartMs = performance.now();
        state.playStartFrame = state.frame >= Math.round(DURATION_SEC * state.fps) ? 0 : state.frame;
        els.btnPlay.textContent = "⏸ 暂停";
        state.rafId = requestAnimationFrame(tickPlay);
      }
    });
  }

  if (els.slider) {
    els.slider.addEventListener("input", function () {
      window.__seekFrame(Number(els.slider.value), state.fps);
    });
  }

  document.querySelectorAll("[data-scene-frame]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      window.__seekFrame(Number(btn.getAttribute("data-scene-frame")), DEFAULT_FPS);
    });
  });

  document.querySelectorAll("[data-aspect-btn]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      window.__configure({ aspectRatio: btn.getAttribute("data-aspect-btn") });
    });
  });

  if (els.btnRender) {
    els.btnRender.addEventListener("click", function () {
      window.__setRenderMode(!state.renderMode);
    });
  }

  // URL Query Bootstrap (?aspect=16:9&render=1&frame=75&fps=60)
  var params = new URLSearchParams(window.location.search);
  var urlCfg = {};
  if (params.get("aspect")) urlCfg.aspectRatio = params.get("aspect");
  if (params.get("headline")) urlCfg.headline = params.get("headline");
  if (params.get("subline")) urlCfg.subline = params.get("subline");
  if (params.get("repo")) urlCfg.repoSlug = params.get("repo");
  if (params.get("version")) urlCfg.version = params.get("version");
  if (params.get("accent")) urlCfg.accentHex = params.get("accent");
  applyConfigToDom();
  if (Object.keys(urlCfg).length) window.__configure(urlCfg);
  if (params.get("render") === "1") window.__setRenderMode(true);
  var initFps = Number(params.get("fps")) || DEFAULT_FPS;
  var initFrame = params.has("frame") ? Number(params.get("frame")) : 80;
  renderAt(initFrame, initFps);
})();
