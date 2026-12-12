(function () {
  "use strict";

  var DEFAULT_FPS = 50;
  var DURATION_SEC = 8.0;
  var DEFAULT_ACCENT_HEX = "#F59E0B";
  var HEX_COLOR_RE = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;
  var SCENES = [
    { id: "hook_title", label: "Hook Title", startSec: 0.0, endSec: 2.2 },
    { id: "macro_sweep", label: "Macro Sheen Sweep", startSec: 2.2, endSec: 5.2 },
    { id: "kv_lockup", label: "KV Final Lockup", startSec: 5.2, endSec: 8.0 }
  ];

  var config = {
    eyebrow: "COMMERCIAL MACRO · 50FPS",
    headline: "拒绝死锁 · 零塑料感积木画布",
    subline: "Comfy Scratch Studio v0.2",
    kvTagline: "ZERO DEADLOCK · RTX 5070 NVENC",
    kvBadge: "MIT OPEN SOURCE EDITION",
    accentHex: "#F59E0B",
    aspectRatio: "9:16"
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
    eyebrowRow: document.getElementById("eyebrow-row"),
    eyebrowText: document.getElementById("eyebrow-text"),
    headline: document.getElementById("headline"),
    sublineWrap: document.getElementById("subline-wrap"),
    subline: document.getElementById("subline"),
    accentRule: document.getElementById("accent-rule"),
    safeTopZone: document.getElementById("safe-top-zone"),
    safeGuide: document.getElementById("safe-guide"),
    bgGrid: document.getElementById("bg-grid"),
    rimTop: document.getElementById("rim-top"),
    rimBottom: document.getElementById("rim-bottom"),
    macroChamber: document.getElementById("macro-chamber"),
    slabBack: document.getElementById("slab-back"),
    slabMid: document.getElementById("slab-mid"),
    slabFront: document.getElementById("slab-front"),
    slabMeterFill: document.getElementById("slab-meter-fill"),
    fluidHalo: document.getElementById("fluid-ribbon-halo"),
    fluidCore: document.getElementById("fluid-ribbon-core"),
    fluidSpec: document.getElementById("fluid-ribbon-spec"),
    drop1: document.getElementById("drop-1"),
    drop2: document.getElementById("drop-2"),
    drop3: document.getElementById("drop-3"),
    amberSweep: document.getElementById("amber-sweep"),
    lensHud: document.getElementById("lens-hud"),
    stageTc: document.getElementById("stage-tc"),
    kvLockup: document.getElementById("kv-lockup"),
    kvEmblemWrap: document.getElementById("kv-emblem-wrap"),
    kvCrestOuter: document.getElementById("kv-crest-outer"),
    kvTagline: document.getElementById("kv-tagline"),
    kvHeadline: document.getElementById("kv-headline"),
    kvDividerBar: document.getElementById("kv-divider-bar"),
    kvSubline: document.getElementById("kv-subline"),
    kvBadge: document.getElementById("kv-badge"),
    kvSheen: document.getElementById("kv-sheen"),
    slider: document.getElementById("frame-slider"),
    readout: document.getElementById("dock-readout"),
    btnPlay: document.getElementById("btn-play"),
    btnGuide: document.getElementById("btn-guide"),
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

  function formatTimecode(frame, fps) {
    var totalSec = Math.floor(frame / fps);
    var ff = Math.floor(frame % fps);
    var ss = totalSec % 60;
    var mm = Math.floor(totalSec / 60) % 60;
    return "TC 00:" + pad2(mm) + ":" + pad2(ss) + ":" + pad2(ff);
  }

  function sceneForTime(t) {
    for (var i = SCENES.length - 1; i >= 0; i--) {
      if (t >= SCENES[i].startSec) return SCENES[i].id;
    }
    return SCENES[0].id;
  }

  function buildFluidPath(t) {
    var waveAmp = lerp(68, 22, easeInOutCubic(norm(t, 1.4, 4.9)));
    var crestY = 300 - Math.sin(t * 2.4) * waveAmp;
    var ctrl1Y = 175 + Math.cos(t * 2.0) * (waveAmp * 0.9);
    var ctrl2Y = 430 - Math.sin(t * 2.2 + 0.8) * (waveAmp * 0.85);
    var endY = 275 + Math.cos(t * 1.7) * (waveAmp * 0.5);
    return "M -40 " + (380 - Math.sin(t * 1.6) * 28).toFixed(2) +
      " C 130 " + ctrl1Y.toFixed(2) +
      ", 260 " + crestY.toFixed(2) +
      ", 360 " + ctrl2Y.toFixed(2) +
      " S 540 " + endY.toFixed(2) + ", 650 " + (245 + Math.sin(t * 1.3) * 18).toFixed(2);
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

  function applyConfigToDom() {
    els.eyebrowText.textContent = config.eyebrow;
    els.headline.textContent = config.headline;
    els.subline.textContent = config.subline;
    els.kvTagline.textContent = config.kvTagline;
    els.kvHeadline.textContent = config.headline;
    els.kvSubline.textContent = config.subline;
    els.kvBadge.textContent = config.kvBadge;
    config.accentHex = sanitizeHexColor(config.accentHex, DEFAULT_ACCENT_HEX);
    document.documentElement.style.setProperty("--accent", config.accentHex);
    els.body.dataset.aspect = config.aspectRatio;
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

    // Scene 1: Top 26% Safe Typography Entrance (0.0s - 2.2s)
    var eyebrowIn = easeOutCubic(norm(t, 0.08, 0.65));
    var titleIn = easeOutExpo(norm(t, 0.22, 1.05));
    var subIn = easeOutCubic(norm(t, 0.55, 1.25));
    var ruleScale = easeOutExpo(norm(t, 0.45, 1.3));

    // Scene 3 Crossfade out of top/macro chamber (5.0s - 5.8s)
    var kvFade = easeInOutCubic(norm(t, 5.05, 5.85));
    var topMacroOpacity = 1 - kvFade;

    els.safeTopZone.style.opacity = topMacroOpacity.toFixed(4);
    els.safeTopZone.style.transform = "translate3d(0," + (-18 * kvFade).toFixed(2) + "px,0)";

    els.eyebrowRow.style.opacity = eyebrowIn.toFixed(4);
    els.eyebrowRow.style.transform = "translate3d(0," + lerp(12, 0, eyebrowIn).toFixed(2) + "px,0)";

    els.headline.style.opacity = titleIn.toFixed(4);
    els.headline.style.transform = "translate3d(0," + lerp(110, 0, titleIn).toFixed(2) + "%,0)";

    els.sublineWrap.style.opacity = subIn.toFixed(4);
    els.sublineWrap.style.transform = "translate3d(" + lerp(-14, 0, subIn).toFixed(2) + "px,0,0)";
    els.accentRule.style.transform = "scaleX(" + ruleScale.toFixed(4) + ")";

    // Safe-zone guide hides cleanly during KV lockup
    if (els.safeGuide) {
      els.safeGuide.style.opacity = (1 - kvFade).toFixed(4);
    }

    // Ambient Rim Glows & Grid
    els.bgGrid.style.opacity = lerp(0.9, 0.25, kvFade).toFixed(4);
    els.rimTop.style.opacity = (0.55 + 0.35 * Math.sin(t * 1.1)).toFixed(4);
    els.rimBottom.style.opacity = (0.45 + 0.4 * Math.cos(t * 0.9)).toFixed(4);

    // Scene 1-2: Anodized Slabs & Gravity Snap Alignment
    els.macroChamber.style.opacity = topMacroOpacity.toFixed(4);
    els.macroChamber.style.transform = "scale(" + lerp(1, 0.93, kvFade).toFixed(4) + ")";

    var slabEnter = easeOutExpo(norm(t, 0.35, 1.8));
    var alignSnap = easeInOutCubic(norm(t, 2.35, 4.15));
    var bx = lerp(-24, lerp(-7, 0, alignSnap), slabEnter);
    var mx = lerp(24, lerp(6, 0, alignSnap), slabEnter);
    var fx = lerp(-18, lerp(-2, 0, alignSnap), slabEnter);

    els.slabBack.style.opacity = slabEnter.toFixed(4);
    els.slabBack.style.transform = "translate3d(" + bx.toFixed(2) + "cqw," + lerp(-22, -14, slabEnter).toFixed(2) + "cqh,0)";
    els.slabMid.style.opacity = slabEnter.toFixed(4);
    els.slabMid.style.transform = "translate3d(" + mx.toFixed(2) + "cqw,0,0)";
    els.slabFront.style.opacity = slabEnter.toFixed(4);
    els.slabFront.style.transform = "translate3d(" + fx.toFixed(2) + "cqw," + lerp(22, 14, slabEnter).toFixed(2) + "cqh,0)";
    els.slabMeterFill.style.transform = "scaleX(" + easeOutCubic(norm(t, 0.9, 4.8)).toFixed(4) + ")";

    // Deterministic Molten Amber Fluid SVG Ribbon
    var ribbonPath = buildFluidPath(t);
    var ribbonReveal = easeOutExpo(norm(t, 0.4, 2.3));
    var dashLen = 1100;
    var dashOffset = dashLen * (1 - ribbonReveal);

    [els.fluidHalo, els.fluidCore, els.fluidSpec].forEach(function (pathEl) {
      pathEl.setAttribute("d", ribbonPath);
      pathEl.setAttribute("stroke-dasharray", String(dashLen));
      pathEl.setAttribute("stroke-dashoffset", dashOffset.toFixed(2));
    });

    els.drop1.setAttribute("cx", (165 + Math.sin(t * 1.9) * 34).toFixed(2));
    els.drop1.setAttribute("cy", (255 + Math.cos(t * 2.2) * 26).toFixed(2));
    els.drop2.setAttribute("cx", (435 + Math.cos(t * 1.5) * 28).toFixed(2));
    els.drop2.setAttribute("cy", (220 + Math.sin(t * 2.0) * 30).toFixed(2));
    els.drop3.setAttribute("cx", (305 + Math.sin(t * 2.4 + 1.1) * 38).toFixed(2));
    els.drop3.setAttribute("cy", (405 + Math.cos(t * 1.7) * 20).toFixed(2));

    // Warm Amber 45-deg Specular Sheen Sweep (fires in Scene 1 & climax in Scene 2)
    var sweep1 = norm(t, 0.85, 2.05);
    var sweep2 = norm(t, 2.55, 4.35);
    var sweepPos = sweep2 > 0 ? lerp(-48, 152, easeInOutCubic(sweep2)) : lerp(-48, 152, easeInOutCubic(sweep1));
    var sweepAlpha = (sweep1 > 0 && sweep1 < 1) ? Math.sin(sweep1 * Math.PI) * 0.65
      : ((sweep2 > 0 && sweep2 < 1) ? Math.sin(sweep2 * Math.PI) * 0.95 : 0);
    els.amberSweep.style.left = sweepPos.toFixed(2) + "%";
    els.amberSweep.style.opacity = sweepAlpha.toFixed(4);

    els.stageTc.textContent = formatTimecode(clampedFrame, safeFps);

    // Scene 3: Final Commercial KV Lockup (5.2s - 8.0s)
    var kvIn = easeOutExpo(norm(t, 5.25, 6.25));
    var kvTextIn = easeOutCubic(norm(t, 5.55, 6.45));
    var kvDivider = easeOutExpo(norm(t, 5.75, 6.65));
    var kvBadgeIn = easeOutCubic(norm(t, 6.0, 6.75));
    var kvSheenT = norm(t, 6.45, 7.65);

    els.kvLockup.style.opacity = kvFade.toFixed(4);
    els.kvEmblemWrap.style.transform = "scale(" + lerp(0.84, 1, kvIn).toFixed(4) + ") translate3d(0," + lerp(22, 0, kvIn).toFixed(2) + "px,0)";
    els.kvCrestOuter.setAttribute("stroke-dasharray", "210");
    els.kvCrestOuter.setAttribute("stroke-dashoffset", (210 * (1 - kvIn)).toFixed(2));
    els.kvTagline.style.opacity = kvTextIn.toFixed(4);
    els.kvHeadline.style.opacity = kvTextIn.toFixed(4);
    els.kvHeadline.style.transform = "translate3d(0," + lerp(16, 0, kvTextIn).toFixed(2) + "px,0)";
    els.kvDividerBar.style.transform = "scaleX(" + kvDivider.toFixed(4) + ")";
    els.kvSubline.style.opacity = kvDivider.toFixed(4);
    els.kvBadge.style.opacity = kvBadgeIn.toFixed(4);
    els.kvBadge.style.transform = "translate3d(0," + lerp(10, 0, kvBadgeIn).toFixed(2) + "px,0)";
    els.kvSheen.style.left = lerp(-45, 145, easeInOutCubic(kvSheenT)).toFixed(2) + "%";
    els.kvSheen.style.opacity = (kvSheenT > 0 && kvSheenT < 1 ? Math.sin(kvSheenT * Math.PI) * 0.75 : 0).toFixed(4);

    // Update Preview Dock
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
        } else if (typeof nextConfig[key] === "string" && nextConfig[key].trim()) {
          config[key] = nextConfig[key].trim();
        }
      });
      if (["9:16", "16:9", "1:1"].indexOf(config.aspectRatio) === -1) {
        config.aspectRatio = "9:16";
      }
      applyConfigToDom();
      syncFields();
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
      packId: "pack_01_tvc_macro",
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
      const visible = els.body.dataset.guide === "1";
      els.btnGuide.classList.toggle("is-active", visible);
      els.btnGuide.setAttribute("aria-pressed", String(visible));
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
        event.target.matches("input[type=text],textarea")) return;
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
  const fields = document.querySelectorAll("[data-key]");
  function syncFields() {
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

  // URL Query Bootstrap (?aspect=9:16&render=1&frame=45&fps=50)
  var params = new URLSearchParams(window.location.search);
  var urlCfg = {};
  if (params.get("aspect")) urlCfg.aspectRatio = params.get("aspect");
  if (params.get("headline")) urlCfg.headline = params.get("headline");
  if (params.get("subline")) urlCfg.subline = params.get("subline");
  if (params.get("accent")) urlCfg.accentHex = params.get("accent");
  applyConfigToDom();
  syncFields();
  if (Object.keys(urlCfg).length) window.__configure(urlCfg);
  if (params.get("render") === "1") window.__setRenderMode(true);
  var initFps = resolveFps(params.has("fps") ? params.get("fps") : undefined, false);
  var initFrame = params.has("frame") ? Number(params.get("frame")) : 52;
  renderAt(initFrame, initFps);
})();
