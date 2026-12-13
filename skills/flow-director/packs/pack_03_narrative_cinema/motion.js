(() => {
  "use strict";
  const defaults = {
    "headline": "末班渡船",
    "subline": "北岸渡口　·　清晨 05:12",
    "characterName": "林　遥",
    "characterRole": "北岸的守灯人",
    "quoteLine": "雾散以前，船还会回来吗？",
    "paletteHex": [
      "#374651",
      "#B58B57",
      "#D9C7A3"
    ],
    "directorCredit": "林间映画",
    "musicCredit": "音愿工坊",
    "colophon": "潮路文库",
    "accentHex": "#DBB77D",
    "aspectRatio": "16:9"
  };
  const scenes = [
    { id: "act_prelude", label: "Act Prelude", startSec: 0, endSec: 2.5 },
    { id: "character_plate", label: "Character Plate", startSec: 2.5, endSec: 5.2 },
    { id: "credits_outro", label: "Cinema Credits", startSec: 5.2, endSec: 7.5 }
  ];
  const durationSec = scenes.at(-1).endSec;
  const config = { ...defaults };
  const byId = id => document.getElementById(id);
  const all = selector => [...document.querySelectorAll(selector)];
  const stage = byId("stage"), slider = byId("frame-slider"), play = byId("btn-play");
  let frame = 0, fps = 50, playback = 0;
  const total = () => Math.round(durationSec * fps);
  const clamp = x => Math.min(1, Math.max(0, x));
  const ease = x => 1 - (1 - clamp(x)) ** 3;
  const pad = n => String(Math.floor(n)).padStart(2, "0");
  function resolveFps(value = fps) {
    return [50, 60].includes(Number(value)) ? Number(value) : 50;
  }
  function sanitizeHexColor(value, fallback) {
    if (typeof value !== "string" || !/^#(?:[a-f0-9]{3}|[a-f0-9]{6})$/i.test(value.trim())) return fallback;
    const hex = value.trim().toUpperCase();
    return hex.length === 4 ? hex.replace(/[A-F0-9]/g, "$&$&") : hex;
  }
  function palette(raw) {
    const values = typeof raw === "string" ? raw.split(/[,，\s]+/) : Object.values(raw || {});
    const colors = values.map(v => sanitizeHexColor(v, "")).filter(Boolean).slice(0, 4);
    if (!colors.length) return defaults.paletteHex.slice();
    if (colors.length === 1) colors.push(defaults.paletteHex.find(v => v !== colors[0]));
    return colors;
  }

  // Measure the widest tracking once per edit or resize, independent of seek order.
  function fitType() {
    const title = document.querySelector("h1");
    const tracking = title.style.letterSpacing;
    title.style.letterSpacing = ".24em";
    for (const scene of all(".scene")) {
      const fields = [...scene.querySelectorAll("[data-text]")];
      fields.forEach(el => el.style.fontSize = "");
      const sizes = fields.map(el => parseFloat(getComputedStyle(el).fontSize));
      const fits = () => {
        const rect = scene.getBoundingClientRect();
        return scene.firstElementChild.getBoundingClientRect().top >= rect.top &&
          scene.lastElementChild.getBoundingClientRect().bottom <= rect.bottom &&
          scene.scrollWidth <= scene.clientWidth;
      };
      for (let k = .95; !fits() && k > .01; k *= .9) {
        fields.forEach((el, i) => el.style.fontSize = sizes[i] * k + "px");
      }
    }
    title.style.letterSpacing = tracking;
  }

  function drawHarbor(t) {
    byId("sun").setAttribute("cy", 177 - t * 6);
    byId("ferry").setAttribute("transform", "translate(" + (95 + 21*t) + " " + (242 + Math.sin(4*t)) + ")");
    let lines = "";
    for (let i = 0; i < 29; i++) {
      const x = 180 + (8 + i) * Math.sin(9*i + t*1.4);
      const half = (138 - i*4) * (.65 + .34*Math.sin(i*1.8 + t));
      lines += "M" + (x-half).toFixed(2) + " " + (251 + i*4.8).toFixed(2) + "h" + (2*half).toFixed(2);
    }
    byId("tide").setAttribute("d", lines);
  }
  function render(value) {
    frame = Math.max(0, Math.min(total()-1, Math.round(Number(value) || 0)));
    const timeSec = frame / fps;
    const scene = scenes.find(s => timeSec < s.endSec);
    const age = timeSec - scene.startSec;
    const reveal = ease(age / .65);
    const exit = clamp((scene.endSec - timeSec) / .24);
    scenes.forEach((s, i) => {
      const el = byId(s.id);
      el.style.opacity = s === scene ? (.3 + .7 * reveal) * exit : 0;
      el.style.visibility = s === scene ? "visible" : "hidden";
      sceneButtons[i].setAttribute("aria-pressed", s === scene);
    });
    stage.style.setProperty("--reveal", reveal);
    document.querySelector("h1").style.letterSpacing = (.03 + .21 * ease(timeSec / 2.5)) + "em";
    all(".swatch").forEach((chip, i) => {
      chip.style.opacity = ease((timeSec - 2.52 - .08*i) / .32);
    });
    const close = 1 - ease((7.5 - timeSec) / .55);
    document.querySelector(".gate").style.clipPath = "inset(" + (close * 50) + "% 0)";
    drawHarbor(timeSec);
    byId("stock").textContent = fps.toFixed(2) + " FPS · ANAMORPHIC LOCK";
    byId("stage-tc").textContent = "00:00:" + pad(timeSec) + ":" + pad(frame % fps);
    slider.max = total()-1;
    slider.value = frame;
    byId("dock-readout").textContent = String(frame).padStart(3, "0") + "/" + total() + " · " + fps + " FPS";
    return { frame, fps, timeSec, durationSec, progress: timeSec / durationSec, sceneId: scene.id };
  }
  function pause() {
    cancelAnimationFrame(playback);
    playback = 0;
    play.textContent = "播放";
    play.setAttribute("aria-pressed", "false");
  }
  window.__seekFrame = (value, rate) => {
    pause();
    fps = resolveFps(rate);
    return render(value);
  };
  window.__getTimelineMeta = () => ({
    packId: "pack_03_narrative_cinema", version: "0.1.0", license: "MIT",
    defaultFps: 50, durationSec, totalFrames: total(), aspectRatio: config.aspectRatio,
    scenes: scenes.map(s => ({ ...s }))
  });
  window.__setRenderMode = enabled => {
    document.body.dataset.render = enabled ? "1" : "0";
    fitType();
    return Boolean(enabled);
  };
  window.__configure = next => {
    if (next && typeof next === "object") {
      for (const el of all("[data-text]")) {
        const key = el.dataset.text;
        if (typeof next[key] === "string") config[key] = next[key].trim();
        el.textContent = config[key];
      }
      if (["16:9","9:16","1:1"].includes(next.aspectRatio)) config.aspectRatio = next.aspectRatio;
      config.accentHex = sanitizeHexColor(next.accentHex, config.accentHex);
      if ("paletteHex" in next) config.paletteHex = palette(next.paletteHex);
      byId("palette").replaceChildren(...config.paletteHex.map(hex => {
        const chip = document.createElement("span");
        chip.className = "swatch";
        chip.style.setProperty("--fabric", hex);
        chip.textContent = hex;
        return chip;
      }));
      stage.style.setProperty("--accent", config.accentHex);
      document.body.dataset.aspect = config.aspectRatio;
      all("[data-aspect-btn]").forEach(b => b.setAttribute("aria-pressed", b.dataset.aspectBtn === config.aspectRatio));
      all("[data-key]").forEach(input => {
        if (document.activeElement !== input) input.value = config[input.dataset.key];
      });
      fitType();
      render(frame);
    }
    return { ...config, paletteHex: config.paletteHex.slice() };
  };

  const sceneButtons = scenes.map(scene => {
    const btn = document.createElement("button");
    btn.textContent = scene.label;
    btn.style.flex = scene.endSec - scene.startSec;
    btn.onclick = () => window.__seekFrame(scene.startSec * fps);
    byId("scenes").append(btn);
    return btn;
  });
  play.onclick = () => {
    if (playback) return pause();
    const start = performance.now(), first = frame;
    play.setAttribute("aria-pressed", "true");
    play.textContent = "暂停";
    function tick(now) {
      render((first + Math.floor((now - start) * fps / 1000)) % total());
      playback = requestAnimationFrame(tick);
    }
    playback = requestAnimationFrame(tick);
  };
  slider.oninput = () => window.__seekFrame(slider.value);
  byId("step-back").onclick = () => window.__seekFrame(frame - 1);
  byId("step-next").onclick = () => window.__seekFrame(frame + 1);
  all("[data-aspect-btn]").forEach(btn => btn.onclick = () => window.__configure({ aspectRatio: btn.dataset.aspectBtn }));
  const btnGuide = byId("btn-guide"), guide = document.querySelector(".safe-guide");
  btnGuide.onclick = () => {
    guide.hidden = !guide.hidden;
    btnGuide.setAttribute("aria-pressed", String(!guide.hidden));
  };
  byId("btn-render").onclick = () => window.__setRenderMode(true);
  const drawer = byId("typography"), edit = byId("btn-edit");
  edit.onclick = () => {
    drawer.hidden = !drawer.hidden;
    edit.setAttribute("aria-expanded", !drawer.hidden);
  };
  for (const [key, name] of Object.entries({
    headline: "主标题", subline: "时间地点", characterName: "角色", characterRole: "身份",
    quoteLine: "台词摘录", paletteHex: "织物色票（逗号分隔）", accentHex: "铜版画主色",
    directorCredit: "导演", musicCredit: "配乐", colophon: "原画"
  })) {
    const label = document.createElement("label"), input = document.createElement("input");
    label.textContent = name;
    input.dataset.key = key;
    input.oninput = () => window.__configure({ [key]: input.value });
    input.onblur = () => input.value = config[key];
    label.append(input);
    drawer.insertBefore(label, byId("btn-reset"));
  }
  byId("btn-reset").onclick = () => window.__configure({ ...defaults, aspectRatio: config.aspectRatio });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") {
      if (document.body.dataset.render === "1") window.__setRenderMode(false);
      else if (!drawer.hidden) edit.click();
    }
    if (e.target.matches("input,button")) return;
    if (e.code === "Space") { e.preventDefault(); play.click(); }
    if (e.key === "ArrowLeft") byId("step-back").click();
    if (e.key === "ArrowRight") byId("step-next").click();
  });
  const params = new URLSearchParams(location.search);
  window.__configure({ aspectRatio: params.get("aspect"), accentHex: params.get("accent"),
    headline: params.get("headline"), subline: params.get("subline") });
  window.__setRenderMode(params.get("render") === "1");
  window.__seekFrame(params.get("frame") ?? 50, params.get("fps"));
  new ResizeObserver(fitType).observe(stage);
})();
