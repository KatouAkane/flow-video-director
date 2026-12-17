/* flow-board-v1 source=cc0f7b552bdca47a7456103c6ee4b0748dad6b2805d309009cdfbd631da3449c payload=9fa4b5a7e8e96705713719b5fde000de531cf088a1cf340b8b42f610e7172c88 */
"use strict";
"use strict";
(() => {
  // skills/flow-director/studio_web/src/types/dom.ts
  function find(scope, selector) {
    return scope.querySelector(selector);
  }
  function must(scope, selector) {
    const element = find(scope, selector);
    if (!element) throw new Error("Missing board element: " + selector);
    return element;
  }
  function all(scope, selector) {
    return Array.from(scope.querySelectorAll(selector));
  }
  function errorMessage(error) {
    return error instanceof Error ? error.message : String(error);
  }

  // skills/flow-director/studio_web/src/types/protocol.ts
  var POST_JOB_ACTIONS = [
    "rig-preview",
    "clean-patch",
    "close-loop",
    "extract-tail",
    "arc-lock",
    "render-pack",
    "making-of"
  ];
  var JOB_ACTIONS = [...POST_JOB_ACTIONS, "qa", "preview", "assemble", "export-draft"];
  var PACK04_NAMES = ["preview.mp4", "lyrics.srt", "preview.json"];
  function isShotJobAction(value) {
    return value === "rig-preview" || value === "clean-patch" || value === "close-loop" || value === "extract-tail" || value === "render-pack";
  }
  function isDockAction(value) {
    return value === "approve" || value === "preview" || value === "assemble" || value === "making-of" || value === "export-draft";
  }
  function isCloudAction(value) {
    return value === "connect" || value === "disconnect" || value === "teardown" || value === "export-bundle";
  }

  // skills/flow-director/studio_web/src/monitor-hud/render.ts
  function isHudMode(value) {
    return value === "patch" || value === "arc" || value === "play";
  }
  function setMonitorMode(card, svg, mode) {
    must(card, ".monitor").dataset.mode = mode;
    for (const button of all(card, "[data-hud]")) {
      button.setAttribute("aria-pressed", String(button.dataset.hud === mode));
    }
    const video = must(card, "video");
    if (mode !== "play") video.pause();
    video.controls = mode === "play";
    must(card, ".screen").classList.toggle("editing", mode !== "play");
    svg.setAttribute("aria-label", mode === "arc" ? "拖拽定位主体弧顶" : "拖拽框选水印区域");
  }
  var rectanglePath = ([l, t, r, b]) => "M" + l + " " + t + " H" + r + " V" + b + " H" + l + " Z";
  var area = ([l, t, r, b]) => (r - l) * (b - t);
  function drawWatermark(card, svg, box, busy) {
    const { width: w, height: h } = svg.viewBox.baseVal;
    const [l, t, r, b] = box;
    const expand = (d) => [
      Math.max(0, Math.floor(l * w) - d),
      Math.max(0, Math.floor(t * h) - d),
      Math.min(w, Math.ceil(r * w) + d),
      Math.min(h, Math.ceil(b * h) + d)
    ];
    const rect = (selector, [x, y, right, bottom]) => {
      const node = must(svg, selector);
      node.setAttribute("x", String(x));
      node.setAttribute("y", String(y));
      node.setAttribute("width", String(right - x));
      node.setAttribute("height", String(bottom - y));
    };
    const core = expand(0), fade = expand(12), ring = expand(22);
    rect(".box", core);
    rect(".fade", fade);
    must(svg, ".ring").setAttribute("d", rectanglePath(ring) + rectanglePath(fade));
    const pixels = area(ring) - area(fade);
    must(card, ".ring-count").textContent = pixels ? "环带 10 px · " + pixels + " px²" : "无干净环带 · 0 px²";
    card.classList.toggle("invalid", !pixels);
    must(card, "[data-save]").disabled = busy || !pixels;
    must(card, ".coordinates").textContent = JSON.stringify(box);
  }
  function roundEven(value) {
    const lower = Math.floor(value);
    if (value - lower !== 0.5) return Math.round(value);
    return lower % 2 === 0 ? lower : lower + 1;
  }
  function setArcTarget(svg, target) {
    const { width, height } = svg.viewBox.baseVal;
    must(svg, ".target").setAttribute(
      "transform",
      "translate(" + target[0] * width + " " + target[1] * height + ")"
    );
  }
  function drawArc(card, svg, target, anchor, maxZoom) {
    const { width, height } = svg.viewBox.baseVal;
    const factors = [0, 1].map((i) => {
      const t = target[i], s = anchor[i];
      return s === t ? 1 : s < t ? t / s : (1 - t) / (1 - s);
    });
    const zoom = Math.min(maxZoom, Math.max(1, ...factors));
    const crop = must(svg, ".crop");
    const pin = must(svg, ".pin");
    let limited = false;
    for (const [i, size] of [width, height].entries()) {
      const axis2 = i === 0 ? 0 : 1;
      const full = roundEven(size * zoom);
      const delta = roundEven(anchor[axis2] * full) - roundEven(target[axis2] * size);
      const origin = Math.max(0, Math.min(full - size, delta));
      limited ||= origin !== delta;
      crop.setAttribute(axis2 ? "y" : "x", String(origin * size / full));
      crop.setAttribute(axis2 ? "height" : "width", String(size * size / full));
      pin.setAttribute(axis2 ? "cy" : "cx", String(anchor[axis2] * size));
    }
    const pair = ([x, y]) => x.toFixed(3) + ", " + y.toFixed(3);
    must(card, ".anchor-readout").textContent = "源 " + pair(anchor) + " · 目标 " + pair(target) + " · zoom " + zoom.toFixed(3) + "×" + (limited ? " · 已达过扫上限" : "");
  }
  function displayVideo(card, visible) {
    const video = must(card, "video");
    if (!visible) video.pause();
    video.hidden = !visible;
    must(card, ".screen").classList.toggle("video", visible);
    must(card, "[data-switch]").textContent = visible ? "参考原画" : "查看视频";
    must(card, ".variants").hidden = !visible || must(card, ".ready").hidden;
    const play = find(card, "[data-hud=play]");
    if (play) {
      play.hidden = !visible;
      if (visible) play.click();
      else if (must(card, ".monitor").dataset.mode === "play") {
        must(card, "[data-hud=arc]").click();
      }
    }
  }

  // skills/flow-director/studio_web/src/monitor-hud/interaction.ts
  var clamp = (value) => +Math.min(1, Math.max(0, value)).toFixed(6);
  function decodeTuple(raw, count2) {
    const value = JSON.parse(raw ?? "null");
    if (!Array.isArray(value) || value.length !== count2) throw new Error("无效的监视器坐标");
    return value;
  }
  function coordinate(value) {
    if (typeof value !== "number" || !Number.isFinite(value) || value < 0 || value > 1) {
      throw new Error("无效的监视器坐标");
    }
    return value;
  }
  function decodePoint(raw) {
    const [x, y] = decodeTuple(raw, 2);
    return [coordinate(x), coordinate(y)];
  }
  function decodeAnchor(raw) {
    const value = JSON.parse(raw ?? "null");
    if (!Array.isArray(value) || value.length !== 2 && value.length !== 3) {
      throw new Error("无效的监视器坐标");
    }
    const point = [coordinate(value[0]), coordinate(value[1])];
    if (value.length === 2) return point;
    const radius = value[2];
    if (typeof radius !== "number" || !Number.isFinite(radius) || radius < 0.05 || radius > 0.5) {
      throw new Error("无效的监视器坐标");
    }
    return [point[0], point[1], radius];
  }
  function decodeRect(raw) {
    const [l, t, r, b] = decodeTuple(raw, 4);
    return [coordinate(l), coordinate(t), coordinate(r), coordinate(b)];
  }
  function bindWatermark(card, ports) {
    const svg = find(card, ".overlay[data-box]");
    if (!svg) return;
    const monitor = must(card, ".monitor");
    const sid = card.dataset.shotCard;
    if (!sid) throw new Error("缺少分镜标识");
    const initial2 = decodeRect(svg.dataset.box);
    const key = "box:" + sid;
    const draw = (box) => drawWatermark(card, svg, box, ports.isBusy());
    let committed = ports.read(key, initial2);
    let start = null;
    let draft = null;
    draw(committed);
    const point = (event) => {
      const bounds = svg.getBoundingClientRect();
      return [
        clamp((event.clientX - bounds.left) / bounds.width),
        clamp((event.clientY - bounds.top) / bounds.height)
      ];
    };
    const move = (event) => {
      if (!start || !event.isPrimary) return;
      const [x, y] = point(event), [a, b] = start;
      if (x === a || y === b) return;
      draft = [Math.min(x, a), Math.min(y, b), Math.max(x, a), Math.max(y, b)];
      draw(draft);
    };
    svg.onpointerdown = (event) => {
      if (!event.isPrimary || event.button !== 0 || monitor.dataset.mode !== "patch") return;
      svg.setPointerCapture(event.pointerId);
      start = point(event);
    };
    svg.onpointermove = move;
    svg.onpointerup = (event) => {
      if (!start || !event.isPrimary) return;
      move(event);
      if (draft) {
        committed = draft;
        ports.store(key, committed);
      }
      start = draft = null;
    };
    svg.onpointercancel = () => {
      if (start) {
        start = draft = null;
        draw(committed);
      }
    };
    must(card, "[data-reset]").onclick = () => {
      committed = initial2;
      draw(initial2);
      ports.store(key, initial2);
    };
    must(card, "[data-save]").onclick = () => ports.run("watermark", { shot_id: sid, watermark_box_norm: committed }, () => ports.flash(sid + " 水印框已保存"));
  }
  function bindOnion(card, index, ports) {
    const image = find(card, ".onion-skin");
    if (!image) return;
    const previous = ports.cards[index - 1];
    if (!previous) throw new Error("缺少前镜叠影来源");
    const toggle = must(card, "[data-onion]");
    const slider = must(card, "[data-opacity]");
    const source = must(card, ".onion-source");
    const output = must(card, ".onion-tools output");
    const opacity = () => {
      image.style.opacity = String(Number(slider.value) / 100);
      output.textContent = slider.value + "%";
    };
    slider.oninput = opacity;
    opacity();
    toggle.onclick = async () => {
      if (!image.hidden) {
        image.hidden = true;
        toggle.setAttribute("aria-pressed", "false");
        source.textContent = "";
        return;
      }
      toggle.disabled = true;
      try {
        if (ports.isStudio && previous.dataset.relay === "true") {
          await ports.loadMedia(image, "relay", previous.dataset.shotCard);
          await image.decode();
          source.textContent = "前镜净尾帧";
        } else {
          throw new Error("暂无前镜尾帧");
        }
      } catch (error) {
        const ref = find(previous, ".screen img:not(.onion-skin)");
        if (!ref) return ports.flash((error instanceof Error ? error.message : "暂无前镜尾帧") + " · 无可用参考原画");
        if (image.src.startsWith("blob:")) URL.revokeObjectURL(image.src);
        image.src = ref.src;
        source.textContent = "前镜参考原画";
      } finally {
        toggle.disabled = false;
      }
      image.hidden = false;
      toggle.setAttribute("aria-pressed", "true");
    };
  }
  function bindArc(card, index, ports) {
    const svg = find(card, ".overlay[data-anchor]");
    if (!svg) return;
    const target = decodePoint(svg.dataset.target);
    const anchor = decodeAnchor(svg.dataset.anchor);
    const maxZoom = Number(svg.dataset.maxZoom);
    const sid = card.dataset.shotCard;
    if (!sid) throw new Error("缺少分镜标识");
    const monitor = must(card, ".monitor");
    const { width: w, height: h } = svg.viewBox.baseVal;
    for (const button of all(card, "[data-hud]")) {
      button.onclick = () => {
        const mode = button.dataset.hud;
        if (isHudMode(mode)) setMonitorMode(card, svg, mode);
      };
    }
    setMonitorMode(card, svg, "arc");
    setArcTarget(svg, target);
    const draw = () => drawArc(card, svg, target, [anchor[0], anchor[1]], maxZoom);
    draw();
    const move = (event) => {
      if (!event.isPrimary || monitor.dataset.mode !== "arc" || !svg.hasPointerCapture(event.pointerId)) return;
      const transform = svg.getScreenCTM();
      if (!transform) return;
      const p = new DOMPoint(event.clientX, event.clientY).matrixTransform(transform.inverse());
      anchor[0] = clamp(p.x / w);
      anchor[1] = clamp(p.y / h);
      draw();
    };
    svg.addEventListener("pointerdown", (event) => {
      if (!event.isPrimary || event.button !== 0 || monitor.dataset.mode !== "arc") return;
      svg.setPointerCapture(event.pointerId);
      move(event);
    });
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerup", move);
    must(card, "[data-arc-save]").onclick = () => {
      const saved = anchor.length === 3 ? [anchor[0], anchor[1], anchor[2]] : [anchor[0], anchor[1]];
      return ports.run("arc-lock", { shot_id: sid, arc_anchor_norm: saved }, () => ports.flash(sid + " 弧顶已保存"));
    };
    bindOnion(card, index, ports);
  }
  function bindMonitorHud(card, index, ports) {
    bindWatermark(card, ports);
    bindArc(card, index, ports);
  }

  // skills/flow-director/studio_web/src/monitor-hud/qa-view.ts
  function showMediaModal(modal, target, title) {
    must(modal, "#modal-title").textContent = title;
    for (const element of all(modal, "img,video,pre")) {
      element.hidden = !element.matches(target);
    }
    modal.showModal();
  }
  function renderGate2Readings(card, report) {
    const panel = must(card, ".qa");
    const f = report.frames, a = report.audio, d = f.frame_displacements || [];
    const jitter = f.jitter_frame_indices?.length || 0;
    const collapse = f.collapse_frame_indices?.length || 0;
    const seamValue = f.seam_mse;
    const seam = typeof seamValue === "number" && Number.isFinite(seamValue) ? seamValue.toFixed(2) + " · " + (f.loop_seamless ? "可循环" : "接缝超限") : "未测";
    const count2 = d.length + 1;
    const max = d.reduce((higher, next) => Math.max(higher, next), 0);
    must(panel, "polyline").setAttribute("points", "0,50 " + d.map((v, i) => 500 * (i + 1) / Math.max(1, d.length) + "," + (50 - 48 * v / Math.max(1, max))).join(" "));
    const range = must(panel, "rect");
    range.setAttribute("x", String(500 * f.best_start_frame / count2));
    range.setAttribute("width", String(500 * (f.best_end_frame + 1 - f.best_start_frame) / count2));
    const contamination = a.tonal_contamination_score;
    const score = typeof contamination === "number" && Number.isFinite(contamination) ? Math.round(100 * (1 - contamination)) : null;
    const readings = must(panel, ".readings");
    readings.textContent = "位移峰值 " + max.toFixed(2) + " · 跳帧 " + jitter + " · 崩坏 " + collapse + " · 截尾窗 " + f.trim_start_sec.toFixed(2) + "–" + f.trim_end_sec.toFixed(2) + " s · seam_mse " + seam + " · ASMR 纯净度 " + (a.has_audio === false ? "无音轨" : (score === null ? "未测 " : score + "% ") + (a.mute_original ? "静音" : "保留"));
    readings.classList.toggle("bad", Boolean(a.mute_original) || Boolean(collapse));
    must(panel, ".purity").style.setProperty("--score", (score ?? 0) + "%");
    panel.hidden = false;
    must(card, "[data-sheet]").hidden = false;
  }

  // skills/flow-director/studio_web/src/inspector/index.ts
  function bindCopy(root, flash) {
    const copy = async (source) => {
      const text = source.textContent ?? "";
      let ok = false;
      try {
        const clipboard = root.defaultView?.navigator.clipboard;
        if (!clipboard) throw new Error("Clipboard unavailable");
        await clipboard.writeText(text);
        ok = true;
      } catch {
        const box = root.createElement("textarea");
        box.value = text;
        box.style.cssText = "position:fixed;inset:auto 5% 100px;width:90%;height:100px;z-index:10;background:var(--slot);color:var(--text);border:1px solid var(--amber)";
        root.body.append(box);
        box.select();
        box.onblur = () => box.remove();
        try {
          ok = root.execCommand("copy");
        } catch {
          ok = false;
        }
        if (ok) box.remove();
      }
      flash(ok ? "已复制到剪贴板" : "已选中，请按 Ctrl+C");
      return ok;
    };
    for (const button of all(root, "[data-copy]")) {
      button.onclick = () => {
        const selector = button.dataset.copy;
        const source = selector ? find(button.closest("article") || root, selector) : null;
        if (source) void copy(source);
      };
    }
    return copy;
  }
  function bindInspector(options) {
    const { root, cards, modal, prefs, isStudio, isBusy, run, loadMedia, copy, flash, show, refresh } = options;
    let inboxCount = 0;
    function progress() {
      const archived = all(root, "[data-done-check]:checked").length;
      must(root, "#progress").textContent = "已复制 " + all(root, ".is-copied").length + "/" + cards.length + (isStudio ? "　入箱 " + inboxCount : "　归档 " + archived) + "/" + cards.length;
      if (isStudio) must(root, "#inbox").textContent = "已下载归档 " + archived + " / " + cards.length;
    }
    const hudPorts = {
      cards,
      isStudio,
      isBusy,
      read: prefs.read,
      store: prefs.store,
      run,
      flash,
      loadMedia
    };
    cards.forEach((card, index) => {
      const sid = card.dataset.shotCard ?? "";
      if (!sid) return;
      const check = must(card, "[data-done-check]");
      const button = must(card, "[data-copy-btn]");
      const expand = must(card, "[data-expand]");
      expand.onclick = () => {
        const open = expand.getAttribute("aria-expanded") !== "true";
        expand.setAttribute("aria-expanded", String(open));
        expand.textContent = open ? "收起指令" : "展开 5 段指令";
      };
      check.checked = prefs.read("done:" + sid, false);
      card.classList.toggle("is-done", check.checked);
      check.onchange = () => {
        card.classList.toggle("is-done", check.checked);
        prefs.store("done:" + sid, check.checked);
        progress();
      };
      function copied() {
        button.classList.add("is-copied");
        button.classList.remove("primary");
        button.textContent = "已复制 Prompt";
        progress();
      }
      if (prefs.read("copied:" + sid, false)) copied();
      button.onclick = async () => {
        const ok = await copy(must(card, ".prompt-code"));
        if (ok) {
          copied();
          prefs.store("copied:" + sid, true);
        }
      };
      bindMonitorHud(card, index, hudPorts);
      for (const job of all(card, "[data-job]")) {
        job.onclick = () => {
          const action = job.dataset.job;
          if (!isShotJobAction(action)) return;
          const data = { shot_id: sid };
          if (action === "extract-tail" && cards[index + 1]) data.bind_next_shot = true;
          void run(action, data, () => flash(sid + " · " + job.textContent + "完成"));
        };
      }
      const wire = find(card, "[data-wireframe]");
      if (wire) wire.onclick = async () => {
        try {
          await loadMedia(must(modal, "video"), "media", sid, "wireframe");
          show("video", sid + " · 线框预演");
        } catch (error) {
          flash(errorMessage(error));
        }
      };
      const video = must(card, "video");
      const toggle = must(card, "[data-switch]");
      const variants = all(card, "[data-variant]");
      async function view(variant) {
        const key = card.dataset.mediaKey;
        const position = video.currentTime;
        for (const control of [toggle, ...variants]) control.disabled = true;
        try {
          await loadMedia(video, "media", sid, variant);
          if (card.dataset.mediaKey !== key) {
            URL.revokeObjectURL(video.src);
            video.removeAttribute("src");
            return;
          }
          video.currentTime = position;
          variants.forEach((choice) => choice.setAttribute("aria-pressed", String(choice.dataset.variant === variant)));
          if (video.hidden) displayVideo(card, true);
        } catch (error) {
          flash(errorMessage(error));
          void refresh();
        } finally {
          for (const control of [toggle, ...variants]) control.disabled = false;
        }
      }
      variants.forEach((choice) => {
        choice.onclick = () => {
          const variant = choice.dataset.variant;
          if (variant === "raw" || variant === "processed") void view(variant);
        };
      });
      toggle.onclick = () => {
        if (video.hidden && !video.src) void view(must(card, ".ready").hidden ? "raw" : "processed");
        else displayVideo(card, video.hidden);
      };
      must(card, "[data-sheet]").onclick = async () => {
        try {
          await loadMedia(must(modal, "img"), "sheet", sid);
          show("img", sid + " · 12 帧质检接触表");
        } catch (error) {
          flash(errorMessage(error));
        }
      };
      must(card, "[data-audit]").onclick = () => {
        void run("qa", { shot_id: sid }, (report) => {
          renderGate2Readings(card, report);
          flash(sid + " 质检完成");
        });
      };
    });
    progress();
    function updateStatus(statuses) {
      let count2 = 0;
      for (const card of cards) {
        const status = statuses.find((shot) => shot.shot_id === card.dataset.shotCard);
        if (!status) continue;
        if (status.inbox) count2++;
        const wire = find(card, "[data-wireframe]");
        if (wire) wire.disabled = !status.wireframe;
        card.dataset.relay = String(status.relay_tail);
        must(card, ".ready").hidden = !status.processed;
        const patch = find(card, '[data-job="clean-patch"]');
        if (patch) patch.hidden = !status.can_patch;
        const palette = find(card, ".palette");
        if (palette) palette.replaceChildren(...Object.entries(status.palette_hex).map(([key, hex]) => {
          const dot = root.createElement("i");
          dot.style.backgroundColor = hex;
          dot.title = key + " " + hex;
          return dot;
        }));
        const mediaKey = status.media_key || "";
        if (card.dataset.mediaKey !== mediaKey) {
          const video = must(card, "video");
          if (video.src) {
            video.pause();
            URL.revokeObjectURL(video.src);
            video.removeAttribute("src");
            video.load();
          }
          displayVideo(card, false);
          card.dataset.mediaKey = mediaKey;
        }
        must(card, "[data-switch]").hidden = !status.inbox;
        if (status.qa) renderGate2Readings(card, status.qa);
        else {
          must(card, ".qa").hidden = true;
          must(card, "[data-sheet]").hidden = true;
        }
      }
      inboxCount = count2;
      progress();
    }
    return { updateStatus };
  }

  // skills/flow-director/studio_web/src/job-drawer/client.ts
  function createStudioClient(root, allowStudio) {
    const view = root.defaultView;
    const token = root.querySelector('meta[name="flow-token"]')?.content ?? "";
    const enabled = Boolean(allowStudio && token && /^https?:$/.test(view?.location.protocol ?? ""));
    async function request(route, data, strictLocal = false, writeMotion = false) {
      if (!enabled || !view) throw new Error("离线导演板不连接 Studio");
      const headers = { "X-Flow-Token": token };
      const options = { headers };
      if (strictLocal) Object.assign(options, { mode: "same-origin", redirect: "error", cache: "no-store" });
      if (data) {
        options.method = writeMotion ? "PATCH" : "POST";
        headers["Content-Type"] = "application/json";
        options.body = JSON.stringify(data);
      }
      const res = await view.fetch("/api/" + route, options);
      if (!res.ok) {
        const value = await res.json();
        const message = value && typeof value === "object" && "error" in value ? value.error : null;
        const reason = typeof message === "string" && message ? message : "请求失败";
        throw new Error(strictLocal && !/^[a-z][a-z0-9_]{1,64}$/.test(reason) ? "local_request_failed" : reason);
      }
      return res;
    }
    async function json(route, data) {
      return await (await request(route, data)).json();
    }
    async function localJson(route, data) {
      return await (await request(route, data, true)).json();
    }
    async function localZip(intent, revision) {
      const res = await request("f1/manual", { op: "export", intent, revision }, true);
      const length = res.headers.get("Content-Length") ?? "";
      const n = Number(length);
      if (res.headers.get("Content-Type") !== "application/zip" || !/^\d{1,8}$/.test(length) || n < 22 || n > 16 * 1024 * 1024) throw new Error("invalid_local_zip");
      const blob = await res.blob();
      const prefix = new Uint8Array(await blob.slice(0, 4).arrayBuffer());
      if (blob.size !== n || [80, 75, 3, 4].some((v, i) => prefix[i] !== v)) throw new Error("invalid_local_zip");
      return blob;
    }
    const loadMedia = async (target, kind, sid, variant) => {
      let route = kind + (sid ? "?shot_id=" + encodeURIComponent(sid) : "");
      if (variant) route += (sid ? "&" : "?") + "variant=" + variant;
      const blob = await (await request(route)).blob();
      if (target.src.startsWith("blob:")) URL.revokeObjectURL(target.src);
      target.src = URL.createObjectURL(blob);
    };
    return {
      enabled,
      state: () => json("state"),
      job: (jobId) => json("job?job_id=" + encodeURIComponent(jobId)),
      submit(action, data) {
        return json("job", { action, ...data });
      },
      write(action, data) {
        return json(action, data);
      },
      cloudStatus: () => json("colab"),
      cloudAction: (data) => json("colab", data),
      exportCloudBundle: () => json("colab", { action: "export-bundle" }),
      motion: async (data, write) => (await request("scene-motion", data, true, write)).json(),
      localExports: {
        f1Preview: (shotIds) => localJson("f1/manual", { op: "preview", purpose: "manual_ingredients", shot_ids: shotIds }),
        f1Confirm: (intent, revision, challenge) => localJson(
          "f1/manual",
          { op: "confirm", intent, revision, ...challenge === void 0 ? {} : { challenge } }
        ),
        f1Download: localZip,
        pvReview: (planId) => localJson("pv", { op: "review", plan_id: planId }),
        pvMaterialize: (planId, reviewId, snapshot) => localJson("pv", {
          op: "materialize",
          plan_id: planId,
          review_id: reviewId,
          snapshot_sha256: snapshot,
          confirmation: "materialize-local-pv"
        }),
        pvJob: (jobId) => {
          if (!/^[a-f0-9]{24}$/.test(jobId)) throw new Error("invalid_pv_job");
          return localJson("job?job_id=" + encodeURIComponent(jobId));
        }
      },
      loadMedia
    };
  }

  // skills/flow-director/studio_web/src/job-drawer/index.ts
  function createJobDrawer(options) {
    const { root, cards, modal, client, refresh, flash, show } = options;
    const view = root.defaultView;
    const jobBar = must(root, "#job-bar");
    const approved = must(root, '[data-action="approve"]').disabled;
    let busy = false;
    function lockWrites(locked2) {
      busy = locked2;
      const selectors = "[data-job],[data-action],[data-audit],[data-save],[data-arc-save]";
      for (const button of all(root, selectors)) {
        const card = button.closest("article");
        const job = button.dataset.job;
        const needsMedia = button.hasAttribute("data-audit") || !!job && job !== "render-pack" && job !== "rig-preview";
        button.disabled = locked2 || button.dataset.action === "approve" && approved || needsMedia && !card?.dataset.mediaKey || button.hasAttribute("data-save") && !!card?.classList.contains("invalid");
      }
    }
    async function track(initial2) {
      const started = performance.now();
      let job = initial2;
      jobBar.hidden = false;
      do {
        const pct = job.progress_pct ?? 0;
        must(jobBar, "span").textContent = job.action + " · " + (job.stage || "queued");
        must(jobBar, "progress").value = pct;
        must(jobBar, "output").textContent = pct + "% · " + ((performance.now() - started) / 1e3).toFixed(1) + " s";
        jobBar.classList.toggle("bad", job.status === "failed");
        if (job.status === "failed") throw new Error(job.error);
        if (job.status === "succeeded") return job.result;
        await new Promise((resolve) => setTimeout(resolve, 180));
        job = await client.job(job.job_id);
      } while (true);
    }
    async function locked(task) {
      if (busy) return flash("当前任务仍在运行");
      lockWrites(true);
      try {
        await task();
      } catch (error) {
        flash(errorMessage(error), 8500);
      } finally {
        lockWrites(false);
        await refresh();
      }
    }
    const run = async (action, data, onSuccess) => {
      await locked(async () => {
        const result = action === "approve" ? await client.write("approve", data) : action === "watermark" ? await client.write("watermark", data) : await track(await client.submit(action, data));
        await onSuccess(result);
      });
    };
    async function delivered(action, result) {
      if (action === "approve") {
        view?.location.reload();
        return;
      }
      if (action === "preview" || action === "making-of") {
        const video = must(modal, "video");
        await client.loadMedia(video, action);
        show("video", action === "preview" ? "2s 极速预览成片" : "一鱼两吃 · 分屏幕后花絮");
        if (action === "making-of") {
          try {
            await video.play();
          } catch (error) {
            if (!error || typeof error !== "object" || !("name" in error) || error.name !== "NotAllowedError") throw error;
          }
        }
      } else {
        const path = "path" in result ? result.path : void 0;
        flash(path ? "已交付 · " + path : action + " 已完成", 8500);
      }
    }
    function resume(job) {
      return locked(async () => delivered(job.action, await track(job)));
    }
    function bindDock() {
      for (const button of all(root, "[data-action]")) {
        button.onclick = () => {
          const action = button.dataset.action;
          if (!isDockAction(action)) return;
          if (action === "approve") {
            if (!view?.confirm("确认批准本页 Gate 0 报价并回写工程单？")) return;
            const data = {};
            if (root.body.dataset.high === "1") {
              if (!view.confirm("本次超过单次积分阈值。请再次确认高额报价。")) return;
              data.double_confirmed = true;
            }
            void run(action, data, (result) => delivered(action, result));
            return;
          }
          if (action === "making-of") {
            const ref = find(root, 'article.selected[data-media-key]:not([data-media-key=""])') || cards.find((card) => card.dataset.mediaKey);
            const data = {};
            if (ref?.dataset.shotCard) data.reference_shot_id = ref.dataset.shotCard;
            void run(action, data, (result) => delivered(action, result));
            return;
          }
          void run(action, {}, (result) => delivered(action, result));
        };
      }
    }
    function bindCloud() {
      const toggle = must(root, "#cloud-toggle"), cloud = must(root, "#cloud");
      const secret = must(root, "#secret");
      let cloudBusy = false;
      function cloudState(state) {
        toggle.classList.toggle("connected", state.connected);
        must(root, "#cloud-status").textContent = state.connected ? state.gpu_tier + " · " + state.remote_host + " → " + state.listen_url + (state.drive_synced ? " · Drive 已连接" : "") : state.drive_synced ? "Drive 已同步 · 已请求释放实例" : "本机未连接";
        must(root, "[data-cloud=connect]").disabled = state.connected;
        for (const button of all(root, "[data-cloud=disconnect],[data-cloud=teardown]")) {
          button.disabled = !state.connected;
        }
      }
      async function manageCloud(action) {
        if (cloudBusy) return;
        if (action === "teardown" && !view?.confirm("确认停止 ComfyUI、同步 Drive 并销毁 GPU 实例？")) return;
        cloudBusy = true;
        try {
          if (action === "connect") {
            const token = secret.value.trim();
            secret.value = "";
            const remoteUrl = must(root, "#tunnel").value.trim();
            cloudState(await client.cloudAction({ action, remote_url: remoteUrl, token }));
          } else if (action === "export-bundle") {
            const result = await client.exportCloudBundle();
            flash("已导出 · " + result.notebook, 9500);
          } else {
            cloudState(await (action ? client.cloudAction({ action }) : client.cloudStatus()));
          }
        } catch (error) {
          flash(errorMessage(error), 8e3);
          if (action === "teardown") cloudState({ connected: false });
        } finally {
          cloudBusy = false;
        }
      }
      toggle.onclick = () => {
        cloud.hidden = !cloud.hidden;
        toggle.setAttribute("aria-expanded", String(!cloud.hidden));
        if (cloud.hidden) secret.value = "";
        else {
          must(root, "main").scrollTop = 0;
          void manageCloud();
        }
      };
      for (const button of all(root, "[data-cloud]")) {
        button.onclick = () => {
          if (isCloudAction(button.dataset.cloud)) void manageCloud(button.dataset.cloud);
        };
      }
      void manageCloud();
    }
    return { run, isBusy: () => busy, lockWrites, resume, bindDock, bindCloud };
  }

  // skills/flow-director/studio_web/src/local-exports/index.ts
  var id = (v) => typeof v === "string" && /^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$/.test(v);
  var sha = (v) => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
  var lowerHex = (v, n) => typeof v === "string" && v.length === n && /^[a-f0-9]+$/.test(v);
  var record = (v) => v !== null && typeof v === "object" && !Array.isArray(v) ? v : null;
  var count = (v, max) => typeof v === "number" && Number.isSafeInteger(v) && v >= 0 && v <= max;
  var bad = () => {
    throw new Error("invalid_local_response");
  };
  function reviewQuote(value, selected) {
    const o = record(value);
    if (!o || !id(o.intent) || !sha(o.revision) || typeof o.requires_second_confirmation !== "boolean" || typeof o.available_for_local_confirmation !== "boolean" || !Array.isArray(o.rows) || o.rows.length !== selected.length || !Array.isArray(o.blockers) || o.flow_credits !== null && !count(o.flow_credits, 64e9) || o.cny_fen !== 0 || o.usd_cents !== null) return bad();
    const remaining = new Set(selected);
    for (const row of o.rows) {
      const r = record(row);
      if (!r || !id(r.shot_id) || !remaining.delete(r.shot_id) || r.mode !== "veo_ingredients" || r.provider_tier !== "tier3_commercial_hero" || r.currency !== "flow_credits") return bad();
    }
    return {
      intent: o.intent,
      revision: o.revision,
      credits: o.flow_credits,
      high: o.requires_second_confirmation,
      ready: o.available_for_local_confirmation && o.flow_credits !== null && o.blockers.length === 0
    };
  }
  function readReview(value) {
    const o = record(value);
    if (!o || o.status !== "review_only" || o.pack_id !== "pack_04_anime_book_pv" || o.asset_bytes_verified !== false || !lowerHex(o.review_id, 32) || !sha(o.snapshot_sha256) || !count(o.input_count, 32) || o.expires_in_seconds !== 180 || !Array.isArray(o.artifacts) || o.artifacts.length !== PACK04_NAMES.length || PACK04_NAMES.some((name) => !o.artifacts.includes(name))) return bad();
    const label = o.profile === "landscape_60" ? "横屏 60 fps" : o.profile === "portrait_50" ? "竖屏 50 fps" : bad();
    return {
      correlation: o.review_id,
      snapshot: o.snapshot_sha256,
      deadline: performance.now() + 18e4,
      label,
      inputs: o.input_count
    };
  }
  function bindLocalExports(root, client, shotIds, legacyBusy, lockLegacy) {
    const panel = root.querySelector("#flow-local-exports");
    const view = root.defaultView;
    if (!panel || !view || !client.enabled) return;
    const pvPlan = panel.dataset.pvPlan;
    const f1Enabled = panel.dataset.f1 === "1";
    const pvEnabled = typeof pvPlan === "string" && /^[a-z][a-z0-9_-]{0,31}$/.test(pvPlan);
    if (!f1Enabled && !pvEnabled) return;
    const api = client.localExports;
    let busy = false;
    let active = true;
    let refreshF1 = () => {
    };
    let refreshPv = () => {
    };
    view.addEventListener("pagehide", () => {
      active = false;
    }, { once: true });
    const refresh = () => {
      refreshF1();
      refreshPv();
    };
    function element(parent, tag, label = "") {
      const e = root.createElement(tag);
      e.textContent = label;
      parent.append(e);
      return e;
    }
    function status(parent, lane) {
      const out = element(parent, "output");
      out.dataset.localView = lane;
      out.setAttribute("role", "status");
      return out;
    }
    const set = (out, state, text) => {
      out.dataset.localState = state;
      out.textContent = text;
    };
    function button(parent, action, label, run2) {
      const b = element(parent, "button", label);
      b.type = "button";
      b.dataset.localAction = action;
      b.addEventListener("click", (event) => {
        if (event.isTrusted && !b.disabled) run2();
      });
      return b;
    }
    async function run(out, fail, task) {
      if (!active || busy || legacyBusy()) return;
      busy = true;
      refresh();
      try {
        await task();
      } catch {
        fail();
        set(out, "error", "本地操作未完成。请重新查看当前状态，不会自动重试。");
      } finally {
        busy = false;
        refresh();
      }
    }
    if (f1Enabled) {
      const group = element(panel, "fieldset");
      element(group, "legend", "Flow Ingredients · 本地草案");
      const label = element(group, "label", "选择镜头");
      const select = element(label, "select");
      select.dataset.f1Selection = "1";
      select.multiple = true;
      select.size = 3;
      const choices = new Set(shotIds.filter(id));
      for (const shot of choices) {
        const option = element(select, "option", shot);
        option.value = shot;
      }
      const out = status(group, "f1");
      set(out, "idle", "Veo 3.1 Lite Ingredients · 720p · 8 秒。仅生成离线 ZIP，不上传或扣费。");
      let q = null;
      let challenge;
      let phase = "idle";
      const clear = () => {
        q = null;
        challenge = void 0;
        phase = "idle";
      };
      select.addEventListener("change", () => {
        clear();
        set(out, "idle", "镜头已更改，请先预览报价。");
        refresh();
      });
      const preview = button(group, "f1-preview", "预览报价", () => void run(out, clear, async () => {
        const selected = Array.from(select.selectedOptions, (o) => o.value);
        clear();
        if (selected.length < 1 || selected.length > 16 || selected.some((v) => !choices.has(v))) return bad();
        const next = reviewQuote(await api.f1Preview(selected), selected);
        q = next;
        if (!next.ready) {
          set(out, "blocked", "当前报价或预算未核准，不能确认或导出。");
          return;
        }
        phase = "quoted";
        set(out, "quoted", "预计上限 " + next.credits + " Flow 积分（尚未扣费）。请确认此本地打包报价。");
      }));
      const confirm = (second) => void run(out, clear, async () => {
        const current = q;
        if (!current || !current.ready || (second ? phase !== "high" || !challenge : phase !== "quoted")) return bad();
        const result = record(await api.f1Confirm(current.intent, current.revision, second ? challenge : void 0));
        if (!result || result.intent !== current.intent || result.revision !== current.revision) return bad();
        if (!second && current.high) {
          if (result.status !== "high_confirmation_required" || !id(result.challenge)) return bad();
          challenge = result.challenge;
          phase = "high";
          set(out, "high", "已超过当前单次阈值，请单独再次确认。");
          return;
        }
        if (result.status !== "approved_for_local_pack") return bad();
        challenge = void 0;
        phase = "approved";
        set(out, "approved", "只批准了本地打包。可点击下方按钮导出一次。");
      });
      const primary = button(group, "f1-confirm", "确认报价", () => confirm(false));
      const high = button(group, "f1-high", "再次确认高额报价", () => confirm(true));
      const download = button(group, "f1-zip", "下载本地 Ingredients ZIP", () => void run(out, clear, async () => {
        const current = q;
        if (!current || phase !== "approved") return bad();
        clear();
        const blob = await api.f1Download(current.intent, current.revision);
        if (!active) return;
        const src = URL.createObjectURL(blob);
        const a = root.createElement("a");
        a.download = "flow_ingredients.zip";
        a.href = src;
        a.hidden = true;
        try {
          root.body.append(a);
          a.click();
        } finally {
          a.remove();
          view.setTimeout(() => URL.revokeObjectURL(src), 1500);
        }
        set(out, "downloaded", "已交付本地 ZIP。此确认已用完。");
      }));
      refreshF1 = () => {
        select.disabled = busy;
        preview.disabled = busy || select.selectedOptions.length < 1 || select.selectedOptions.length > 16;
        primary.disabled = busy || phase !== "quoted";
        high.disabled = busy || phase !== "high";
        high.hidden = phase !== "high";
        download.disabled = busy || phase !== "approved";
      };
    }
    if (pvEnabled && pvPlan !== void 0) {
      const group = element(panel, "fieldset");
      element(group, "legend", "Pack_04 · 本地预演");
      const out = status(group, "pv");
      set(out, "idle", "请先查看已配置的本地方案。不会上传素材。");
      const list = element(group, "ul");
      let current = null;
      const clear = () => {
        current = null;
        list.replaceChildren();
      };
      const review = button(group, "pv-review", "查看本地方案", () => void run(out, clear, async () => {
        clear();
        const ready = readReview(await api.pvReview(pvPlan));
        current = ready;
        set(out, "reviewed", ready.label + "，" + ready.inputs + " 个输入。该预审尚未验证素材字节，确认后才本地生成。");
        for (const name of PACK04_NAMES) element(list, "li", name);
      }));
      const publish = button(group, "pv-confirm", "确认生成本地预演", () => void run(out, clear, async () => {
        const reviewed = current;
        clear();
        if (!reviewed || performance.now() >= reviewed.deadline) {
          set(out, "expired", "预审已过期，请重新查看本地方案。");
          return;
        }
        const issued = record(await api.pvMaterialize(pvPlan, reviewed.correlation, reviewed.snapshot));
        if (!issued || issued.action !== "pack04" || issued.status !== "running" || !lowerHex(issued.job_id, 24)) return bad();
        const jobId = issued.job_id;
        const deadline = performance.now() + 12e4;
        lockLegacy(true);
        try {
          set(out, "running", "正在核对本地素材并生成预演。");
          while (active && performance.now() < deadline) {
            const job = record(await api.pvJob(jobId));
            if (!job || job.job_id !== jobId || job.action !== "pack04") return bad();
            if (job.status === "failed") return bad();
            if (job.status === "succeeded") {
              const receipt = record(job.result), files = record(receipt?.artifacts);
              if (!receipt || receipt.status !== "published" || receipt.pack_id !== "pack_04_anime_book_pv" || typeof receipt.durability_confirmed !== "boolean" || !files || Object.keys(files).length !== PACK04_NAMES.length || !PACK04_NAMES.every((name) => sha(files[name]))) return bad();
              for (const name of PACK04_NAMES) element(list, "li", name + " · " + files[name]);
              set(out, receipt.durability_confirmed ? "published" : "durability-unconfirmed", receipt.durability_confirmed ? "本地预演已生成。下方仅显示文件名和 SHA-256。" : "本地预演已发布，但未确认持久化，请先检查。");
              return;
            }
            if (job.status !== "running") return bad();
            await new Promise((resolve) => view.setTimeout(resolve, 250));
          }
          if (active) set(out, "timeout", "本地作业仍可能运行，请检查状态。不会自动重试。");
        } finally {
          lockLegacy(false);
        }
      }));
      refreshPv = () => {
        review.disabled = busy;
        publish.disabled = busy || current === null;
      };
    }
    panel.hidden = false;
    refresh();
  }

  // skills/flow-director/studio_web/src/scene-draft/index.ts
  var endMs = 3e3;
  var graphW = 320;
  var graphH = 112;
  var pad = 10;
  var initial = (duration = endMs) => [
    { ms: 0, pose: [0, 0, 36], ease: [1, 0, 1, 0] },
    { ms: Math.floor(duration * 4 / 5), pose: [8, 0, 36], ease: [0.25, 0.1, 0.25, 1] },
    { ms: duration, pose: [12, 2, 24], ease: [0, 0, 1, 1] }
  ];
  var clamp2 = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
  var axis = (a, b, u) => {
    const w = 1 - u;
    return 3 * w * w * u * a + 3 * w * u * u * b + u * u * u;
  };
  function eased(x, [x1, y1, x2, y2]) {
    if (x === 0 || x === 1) return x;
    let lo = 0, hi = 1;
    for (let k = 0; k < 48; k++) {
      const mid = (lo + hi) / 2;
      if (axis(x1, x2, mid) < x) lo = mid;
      else hi = mid;
    }
    return axis(y1, y2, (lo + hi) / 2);
  }
  function sample(keys, frame, fps) {
    const tick = frame * 1e3;
    const right = keys.findIndex((key) => key.ms * fps > tick);
    if (right < 1) return { pose: keys[right === 0 ? 0 : keys.length - 1].pose, ratio: 0 };
    const a = keys[right - 1], b = keys[right];
    const ratio = eased((tick - a.ms * fps) / ((b.ms - a.ms) * fps), a.ease);
    const mix = (k) => a.pose[k] + (b.pose[k] - a.pose[k]) * ratio;
    return { pose: [mix(0), mix(1), clamp2(mix(2), 2, 100)], ratio };
  }
  function bindSceneDraft(root, client, isBusy) {
    const anchor = root.querySelector(".panel.reel"), activeView = root.defaultView;
    const boardIconNamespace = root.querySelector(".brand > svg.icon")?.namespaceURI;
    if (!anchor || !activeView || !boardIconNamespace || root.getElementById("flow-scene-draft")) return;
    const view = activeView, ns = boardIconNamespace;
    function el(into, tag, text = "") {
      const made = root.createElement(tag);
      if (text) made.textContent = text;
      into.append(made);
      return made;
    }
    function svg(into, tag, attrs) {
      const made = root.createElementNS(ns, tag);
      for (const [key, value] of Object.entries(attrs)) made.setAttribute(key, value);
      into.append(made);
      return made;
    }
    const panel = root.createElement("details");
    panel.id = "flow-scene-draft";
    panel.className = "panel";
    anchor.after(panel);
    const heading = el(panel, "summary", "运镜草稿 · 仅预览/不保存");
    const scope = el(panel, "p", "仅用内置几何示例。调整不会保存、导出或改变分镜。");
    const control = el(panel, "fieldset");
    el(control, "legend", "镜头与关键帧");
    const menu = (text, name, options) => {
      const select = el(el(control, "label", text), "select");
      select.dataset.control = name;
      for (const [value, label] of options) el(select, "option", label).value = value;
      return select;
    };
    const rate = menu("帧率", "rate", [["60", "60 fps"], ["50", "50 fps"]]);
    const lens = menu("镜头", "lens", [["35", "35 mm"], ["50", "50 mm"]]);
    const which = menu("编辑关键帧", "key", [["0", "起点"], ["1", "中间"], ["2", "终点"]]);
    const numberControl = (text, name, min, max, step = 1) => {
      const input = el(el(el(control, "p"), "label", text), "input");
      input.dataset.control = name;
      Object.assign(input, { type: "number", min: String(min), max: String(max), step: String(step) });
      return input;
    };
    const time = numberControl("关键帧毫秒", "time", 0, endMs);
    const poseInputs = [
      numberControl("X 位置", "x", -32, 32),
      numberControl("Y 位置", "y", -32, 32),
      numberControl("Z 位置", "z", 2, 100)
    ];
    const handles = [
      numberControl("x1", "x1", 0, 1, 0.01),
      numberControl("y1", "y1", -2, 2, 0.01),
      numberControl("x2", "x2", 0, 1, 0.01),
      numberControl("y2", "y2", -2, 2, 0.01)
    ];
    const frameNumber = numberControl("预览帧序号", "frame", 0, 179);
    const seek = el(el(control, "label", "逐帧拖动"), "input");
    Object.assign(seek, { type: "range", min: "0", step: "1" });
    seek.dataset.control = "seek";
    const play = el(control, "button", "播放"), reset = el(control, "button", "重置草稿");
    play.type = reset.type = "button";
    play.dataset.control = "play";
    reset.dataset.control = "reset";
    const readout = el(el(panel, "p"), "output");
    readout.dataset.role = "frame-readout";
    const graph = svg(panel, "svg", {
      viewBox: "0 0 320 112",
      width: "320",
      height: "112",
      role: "img",
      "aria-label": "Cubic Bézier 曲线和两个可拖动手柄"
    });
    graph.dataset.role = "curve";
    graph.setAttribute("preserveAspectRatio", "xMidYMid meet");
    graph.style.touchAction = "none";
    const trace = svg(graph, "path", { fill: "none", stroke: "var(--text)", "stroke-width": "2" });
    const grab = [svg(graph, "circle", { r: "8", fill: "var(--text)" }), svg(graph, "circle", { r: "8", fill: "var(--text)" })];
    grab[0].dataset.handle = "0";
    grab[1].dataset.handle = "1";
    graph.append(grab[0]);
    const projection = svg(panel, "svg", {
      viewBox: "0 0 320 180",
      width: "100%",
      height: "180",
      role: "img",
      "aria-label": "2.5D 视差示意，不是渲染成片"
    });
    projection.dataset.role = "planes";
    const proxy = [
      { xyz: [-12, 2, -24], order: 0, w: 12, h: 8 },
      { xyz: [2, 0, 25], order: 1, w: 3, h: 2 },
      { xyz: [5, -2, 25], order: 2, w: 3, h: 2 }
    ];
    let keys = initial(), selected = 0, ordinal = 0, fps = 60, focal = 35;
    let animation = null;
    let drag = null;
    const allowed = () => Math.ceil(keys[2].ms * fps / 1e3) - 1;
    const xPixel = (v) => pad + v * (graphW - 2 * pad);
    const yPixel = (v) => pad + (2 - v) * (graphH - 2 * pad) / 4;
    function draw() {
      const at = keys[selected];
      const out = sample(keys, ordinal, fps), [x, y, z] = out.pose;
      const [x1, y1, x2, y2] = at.ease;
      time.max = String(keys[2].ms);
      time.value = String(at.ms);
      time.disabled = selected !== 1;
      poseInputs.forEach((input, k) => input.value = String(at.pose[k]));
      handles.forEach((input, k) => {
        input.value = String(at.ease[k]);
        input.disabled = selected === keys.length - 1;
      });
      frameNumber.max = seek.max = String(allowed());
      frameNumber.value = seek.value = String(ordinal);
      readout.value = "第 " + ordinal + " 帧 · " + (ordinal * 1e3 / fps).toFixed(2) + " ms · X " + x.toFixed(3);
      readout.dataset.frame = String(ordinal);
      readout.dataset.x = x.toFixed(7);
      readout.dataset.eased = out.ratio.toFixed(9);
      trace.setAttribute("d", "M" + xPixel(0) + " " + yPixel(0) + " C" + xPixel(x1) + " " + yPixel(y1) + " " + xPixel(x2) + " " + yPixel(y2) + " " + xPixel(1) + " " + yPixel(1));
      grab.forEach((point, k) => {
        point.setAttribute("cx", String(xPixel(at.ease[k * 2])));
        point.setAttribute("cy", String(yPixel(at.ease[k * 2 + 1])));
        point.style.display = selected === keys.length - 1 ? "none" : "";
      });
      projection.replaceChildren();
      const visible = proxy.map((p) => ({ ...p, depth: z - p.xyz[2] })).filter((p) => p.depth > 1).sort((a, b) => b.depth - a.depth || a.order - b.order);
      projection.dataset.clipped = String(proxy.length - visible.length);
      for (const plane of visible) {
        const scale = 320 * focal / 36 / plane.depth;
        const w = plane.w * scale, h = plane.h * scale;
        svg(projection, "rect", {
          x: String(160 + (plane.xyz[0] - x) * scale - w / 2),
          y: String(90 - (plane.xyz[1] - y) * scale - h / 2),
          width: String(w),
          height: String(h),
          fill: "var(--panel)",
          stroke: "var(--text)",
          "stroke-width": "2",
          "data-plane": String(plane.order)
        });
      }
    }
    function pause() {
      if (animation !== null) view.cancelAnimationFrame(animation);
      animation = null;
      play.textContent = "播放";
    }
    const edit = (input, integer, apply, event = "change") => {
      input.addEventListener(event, (e) => {
        if (!e.isTrusted || input.disabled) return;
        pause();
        const value = input.valueAsNumber;
        if (Number.isFinite(value) && (!integer || Number.isInteger(value)) && value >= Number(input.min) && value <= Number(input.max)) apply(value);
        draw();
      });
    };
    edit(time, true, (ms) => {
      if (selected === 1 && ms > keys[0].ms && ms < keys[2].ms) keys[1].ms = ms;
    });
    poseInputs.forEach((input, k) => edit(input, true, (n) => keys[selected].pose[k] = n));
    handles.forEach((input, k) => edit(input, false, (n) => keys[selected].ease[k] = n));
    edit(frameNumber, true, (n) => ordinal = n);
    edit(seek, true, (n) => ordinal = n, "input");
    which.addEventListener("change", (e) => {
      if (e.isTrusted && /^[012]$/.test(which.value)) {
        pause();
        selected = Number(which.value);
        draw();
      }
    });
    lens.addEventListener("change", (e) => {
      if (e.isTrusted && (lens.value === "35" || lens.value === "50")) {
        focal = lens.value === "35" ? 35 : 50;
        draw();
      }
    });
    rate.addEventListener("change", (e) => {
      if (!e.isTrusted || rate.value !== "50" && rate.value !== "60") return;
      pause();
      const next = rate.value === "50" ? 50 : 60;
      ordinal = Math.round(ordinal * next / fps);
      fps = next;
      ordinal = Math.min(ordinal, allowed());
      draw();
    });
    reset.addEventListener("click", (e) => {
      if (!e.isTrusted) return;
      pause();
      drag = null;
      keys = initial(keys[2].ms);
      selected = ordinal = 0;
      fps = 60;
      focal = 35;
      rate.value = "60";
      lens.value = "35";
      which.value = "0";
      draw();
    });
    play.addEventListener("click", (e) => {
      if (!e.isTrusted || !panel.open) return;
      if (animation !== null) {
        pause();
        return;
      }
      if (ordinal === allowed()) ordinal = 0;
      const from = ordinal, start = view.performance.now();
      play.textContent = "暂停";
      const step = (now) => {
        if (!panel.open || !panel.isConnected) {
          pause();
          return;
        }
        ordinal = Math.min(allowed(), from + Math.max(0, Math.floor((now - start) * fps / 1e3)));
        draw();
        if (ordinal >= allowed()) pause();
        else animation = view.requestAnimationFrame(step);
      };
      animation = view.requestAnimationFrame(step);
    });
    panel.addEventListener("toggle", () => {
      if (!panel.open) {
        drag = null;
        pause();
      }
    });
    grab.forEach((handle, k) => handle.addEventListener("pointerdown", (e) => {
      if (!e.isTrusted || control.disabled || e.button !== 0 || selected === keys.length - 1) return;
      pause();
      graph.setPointerCapture(e.pointerId);
      drag = { pointer: e.pointerId, handle: k };
    }));
    graph.addEventListener("pointermove", (e) => {
      if (!e.isTrusted || drag?.pointer !== e.pointerId || selected === keys.length - 1) return;
      const matrix = graph.getScreenCTM(), k = drag.handle * 2;
      if (!matrix) return;
      const local = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse());
      const px = (local.x - pad) / (graphW - 2 * pad);
      const py = 2 - (local.y - pad) * 4 / (graphH - 2 * pad);
      if (!Number.isFinite(px) || !Number.isFinite(py)) return;
      keys[selected].ease[k] = Math.round(clamp2(px, 0, 1) * 100) / 100;
      keys[selected].ease[k + 1] = Math.round(clamp2(py, -2, 2) * 100) / 100;
      draw();
    });
    graph.addEventListener("lostpointercapture", () => {
      drag = null;
    });
    if (client.enabled && root.body.classList.contains("studio") && view.location.protocol === "http:" && view.location.hostname === "127.0.0.1") {
      heading.textContent = "镜头运镜 · 本地工程";
      scope.textContent = "载入当前镜头后编辑；仅保存运镜会写入工程。帧率仅用于预览。";
      const row = el(panel, "fieldset");
      row.className = "motion-io";
      control.before(row);
      el(row, "legend", "本地工程");
      const target = el(el(row, "label", "当前镜头"), "select");
      target.dataset.motion = "shot";
      const cards = Array.from(root.querySelectorAll("[data-shot-card]"));
      for (const card of cards) {
        const sid = card.dataset.shotCard ?? "";
        el(target, "option", sid).value = sid;
      }
      const reload = el(row, "button", "载入镜头");
      const save = el(row, "button", "保存运镜");
      reload.type = save.type = "button";
      reload.dataset.motion = "load";
      save.dataset.motion = "save";
      const notice = el(row, "output");
      notice.setAttribute("role", "status");
      notice.dataset.motion = "status";
      let generation = 0;
      let revision = "";
      const current = () => cards.find((card) => card.classList.contains("selected")) ?? cards[0];
      const detach = () => {
        pause();
        drag = null;
        generation++;
        revision = "";
        target.value = current()?.dataset.shotCard ?? "";
        save.disabled = control.disabled = true;
        reload.disabled = !target.value;
        notice.value = "请先载入镜头";
      };
      target.addEventListener("change", (e) => {
        if (!e.isTrusted) return;
        cards.forEach((card) => card.classList.toggle("selected", card.dataset.shotCard === target.value));
        detach();
      });
      for (const jump of root.querySelectorAll("[data-jump]")) {
        jump.addEventListener("click", () => {
          if (current()?.dataset.shotCard !== target.value) detach();
        });
      }
      const transfer = async (e, write) => {
        const sid = target.value;
        if (!e.isTrusted || !panel.open || !panel.isConnected || reload.disabled || !root.body.classList.contains("studio") || sid !== current()?.dataset.shotCard) return;
        if (write && (!revision || save.disabled)) return;
        if (isBusy()) {
          notice.value = "请等待当前任务结束";
          return;
        }
        const ticket = generation;
        const data = write ? { shot_id: sid, revision, keys, focal_mm: focal, preview_fps: fps } : { shot_id: sid };
        pause();
        drag = null;
        reload.disabled = save.disabled = control.disabled = true;
        notice.value = write ? "正在保存" : "正在载入";
        try {
          const reply = await client.motion(data, write);
          if (ticket !== generation) return;
          if (reply.saved !== write || reply.shot_id !== sid || !/^[0-9a-f]{64}$/.test(reply.revision) || !Array.isArray(reply.keys) || reply.keys.length !== 3) throw new Error("motion_receipt");
          keys = reply.keys;
          focal = reply.focal_mm;
          fps = reply.preview_fps;
          selected = ordinal = 0;
          rate.value = String(fps);
          lens.value = String(focal);
          which.value = "0";
          draw();
          revision = reply.revision;
          reload.disabled = save.disabled = control.disabled = false;
          notice.value = sid + (write ? " · 上次写入成功" : " · 已载入");
        } catch {
          if (ticket !== generation) return;
          revision = "";
          reload.disabled = false;
          notice.value = "工程已变化或连接失败，请重新载入";
        }
      };
      reload.addEventListener("click", (e) => void transfer(e, false));
      save.addEventListener("click", (e) => void transfer(e, true));
      detach();
    }
    draw();
  }

  // skills/flow-director/studio_web/src/timeline/index.ts
  function boardPreferences(root, projectId) {
    const prefix = "flow-director:" + projectId + ":";
    return {
      store(key, value) {
        try {
          root.defaultView?.localStorage.setItem(prefix + key, JSON.stringify(value));
        } catch {
        }
      },
      read(key, fallback) {
        try {
          const raw = root.defaultView?.localStorage.getItem(prefix + key);
          if (raw == null) return fallback;
          return JSON.parse(raw) ?? fallback;
        } catch {
          return fallback;
        }
      }
    };
  }
  function bindTimeline(root, cards, prefs) {
    const page = root.documentElement, body = root.body;
    const setTheme = (theme) => {
      page.dataset.theme = theme === "light" ? "light" : "dark";
      prefs.store("theme", page.dataset.theme);
    };
    window.__setTheme = setTheme;
    setTheme(new URLSearchParams(root.defaultView?.location.search).get("theme") || prefs.read("theme", "dark"));
    must(root, "#theme-toggle").onclick = () => setTheme(page.dataset.theme === "light" ? "dark" : "light");
    const grid = must(root, "#grid");
    const view = must(root, "#view");
    const layout = (isGrid) => {
      body.classList.toggle("grid", isGrid);
      grid.setAttribute("aria-pressed", String(isGrid));
      view.setAttribute("aria-pressed", String(!isGrid));
      prefs.store("grid", isGrid);
    };
    layout(prefs.read("grid", false));
    grid.onclick = () => layout(true);
    view.onclick = () => layout(false);
    for (const button of all(root, "[data-jump]")) {
      button.onclick = () => {
        const element = root.getElementById("shot-" + button.dataset.jump);
        if (!element || !cards.includes(element)) return;
        cards.forEach((card) => card.classList.toggle("selected", card === element));
        element.scrollIntoView({ behavior: "smooth", block: "start" });
      };
    }
  }
  function toastFor(root) {
    const toast = must(root, "#toast");
    let timer;
    return (text, delay = 4500) => {
      clearTimeout(timer);
      toast.textContent = text;
      toast.hidden = false;
      if (delay) timer = setTimeout(() => {
        toast.hidden = true;
      }, delay);
    };
  }
  function bindModalControls(root, modal, show) {
    must(root, "[data-close]").onclick = () => modal.close();
    must(root, "[data-open]").onclick = () => show("pre", "PowerShell 离线制片流水线");
    modal.onclose = () => find(modal, "video")?.pause();
  }

  // skills/flow-director/studio_web/src/types/bootstrap.ts
  var BOOTSTRAP_ID = "flow-board-state";
  var isRecord = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  function readBoardBootstrap(root) {
    const script = root.querySelector('script[type="application/json"]#' + BOOTSTRAP_ID);
    const value = JSON.parse(script?.textContent ?? "null");
    if (!isRecord(value) || value.schemaVersion !== 1 || typeof value.studio !== "boolean" || !isRecord(value.project) || typeof value.project.id !== "string" || !isRecord(value.quote) || typeof value.quote.canProceed !== "boolean" || typeof value.quote.requiresDoubleConfirm !== "boolean" || !Array.isArray(value.shots) || value.shots.some((shot, index) => !isRecord(shot) || shot.index !== index || typeof shot.id !== "string")) {
      throw new Error("Unsupported Flow board bootstrap");
    }
    return value;
  }

  // skills/flow-director/studio_web/src/state/mount.ts
  var mounted = /* @__PURE__ */ new WeakSet();
  function mountBoard(root = document) {
    if (mounted.has(root)) return;
    const view = root.defaultView;
    if (!view) return;
    const boot = readBoardBootstrap(root);
    const cards = all(root, "[data-shot-card]");
    if (root.body.dataset.project !== boot.project.id || cards.length !== boot.shots.length || cards.some((card, index) => card.dataset.shotCard !== boot.shots[index].id)) {
      throw new Error("Flow board markup does not match the bootstrap");
    }
    const modal = must(root, "#modal");
    const prefs = boardPreferences(root, boot.project.id);
    const flash = toastFor(root);
    const client = createStudioClient(root, boot.studio);
    const show = (target, title) => showMediaModal(modal, target, title);
    bindTimeline(root, cards, prefs);
    const copy = bindCopy(root, flash);
    bindModalControls(root, modal, show);
    let refreshId = 0;
    const jobs = createJobDrawer({ root, cards, modal, client, refresh, flash, show });
    const inspector = bindInspector({
      root,
      cards,
      modal,
      prefs,
      isStudio: client.enabled,
      isBusy: jobs.isBusy,
      run: jobs.run,
      loadMedia: client.loadMedia,
      copy,
      flash,
      show,
      refresh
    });
    mounted.add(root);
    if (client.enabled) root.body.classList.add("studio");
    bindSceneDraft(root, client, jobs.isBusy);
    if (!client.enabled) return;
    jobs.bindCloud();
    void refresh();
    view.addEventListener("focus", () => {
      void refresh();
    });
    jobs.bindDock();
    bindLocalExports(root, client, boot.shots.map((shot) => shot.id), jobs.isBusy, jobs.lockWrites);
    async function refresh() {
      if (!client.enabled) return;
      const id2 = ++refreshId;
      try {
        const state = await client.state();
        if (id2 !== refreshId) return;
        inspector.updateStatus(state.shots);
        jobs.lockWrites(jobs.isBusy());
        if (!jobs.isBusy() && state.active_job.status === "running" && state.active_job.action !== "pack04") {
          void jobs.resume(state.active_job);
        }
      } catch (error) {
        flash(errorMessage(error));
      }
    }
  }

  // skills/flow-director/studio_web/src/entry.ts
  mountBoard(document);
})();
