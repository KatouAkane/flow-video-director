import { all, errorMessage, find, must } from "../types/dom.js";
import { isShotJobAction, type ActionInputs, type MediaVariant, type RunAction,
  type ShotStatus } from "../types/protocol.js";
import type { MediaLoader } from "../job-drawer/client.js";
import type { Preferences } from "../timeline/index.js";
import { bindMonitorHud, type MonitorHudPorts } from "../monitor-hud/interaction.js";
import { displayVideo } from "../monitor-hud/render.js";
import { renderGate2Readings } from "../monitor-hud/qa-view.js";

export type Toast = (text: string, delay?: number) => void;
export type ShowModal = (target: "img" | "video" | "pre", title: string) => void;

export function bindCopy(root: Document, flash: Toast): (source: Element) => Promise<boolean> {
  const copy = async (source: Element) => {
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
      try { ok = root.execCommand("copy"); } catch { ok = false; }
      if (ok) box.remove();
    }
    flash(ok ? "已复制到剪贴板" : "已选中，请按 Ctrl+C");
    return ok;
  };
  for (const button of all<HTMLButtonElement>(root, "[data-copy]")) {
    button.onclick = () => {
      const selector = button.dataset.copy;
      const source = selector ? find(button.closest("article") || root, selector) : null;
      if (source) void copy(source);
    };
  }
  return copy;
}

export interface InspectorOptions {
  root: Document;
  cards: readonly HTMLElement[];
  modal: HTMLDialogElement;
  prefs: Preferences;
  isStudio: boolean;
  isBusy: () => boolean;
  run: RunAction;
  loadMedia: MediaLoader;
  copy: (source: Element) => Promise<boolean>;
  flash: Toast;
  show: ShowModal;
  refresh: () => Promise<void>;
}

export function bindInspector(options: InspectorOptions) {
  const { root, cards, modal, prefs, isStudio, isBusy, run, loadMedia, copy, flash, show, refresh } = options;
  let inboxCount = 0;
  function progress(): void {
    const archived = all(root, "[data-done-check]:checked").length;
    must(root, "#progress").textContent = "已复制 " + all(root, ".is-copied").length + "/" + cards.length
      + (isStudio ? "　入箱 " + inboxCount : "　归档 " + archived) + "/" + cards.length;
    if (isStudio) must(root, "#inbox").textContent = "已下载归档 " + archived + " / " + cards.length;
  }
  const hudPorts: MonitorHudPorts = {
    cards, isStudio, isBusy, read: prefs.read, store: prefs.store, run, flash, loadMedia,
  };

  cards.forEach((card, index) => {
    const sid = card.dataset.shotCard ?? "";
    if (!sid) return;
    const check = must<HTMLInputElement>(card, "[data-done-check]");
    const button = must<HTMLButtonElement>(card, "[data-copy-btn]");
    const expand = must<HTMLButtonElement>(card, "[data-expand]");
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
    function copied(): void {
      button.classList.add("is-copied");
      button.classList.remove("primary");
      button.textContent = "已复制 Prompt";
      progress();
    }
    if (prefs.read("copied:" + sid, false)) copied();
    button.onclick = async () => {
      const ok = await copy(must(card, ".prompt-code"));
      if (ok) { copied(); prefs.store("copied:" + sid, true); }
    };

    bindMonitorHud(card, index, hudPorts);
    for (const job of all<HTMLButtonElement>(card, "[data-job]")) {
      job.onclick = () => {
        const action = job.dataset.job;
        if (!isShotJobAction(action)) return;
        const data: ActionInputs["extract-tail"] = { shot_id: sid };
        if (action === "extract-tail" && cards[index + 1]) data.bind_next_shot = true;
        void run(action, data, () => flash(sid + " · " + job.textContent + "完成"));
      };
    }
    const wire = find<HTMLButtonElement>(card, "[data-wireframe]");
    if (wire) wire.onclick = async () => {
      try {
        await loadMedia(must<HTMLVideoElement>(modal, "video"), "media", sid, "wireframe");
        show("video", sid + " · 线框预演");
      } catch (error) { flash(errorMessage(error)); }
    };

    const video = must<HTMLVideoElement>(card, "video");
    const toggle = must<HTMLButtonElement>(card, "[data-switch]");
    const variants = all<HTMLButtonElement>(card, "[data-variant]");
    async function view(variant: MediaVariant): Promise<void> {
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
        variants.forEach(choice => choice.setAttribute("aria-pressed", String(choice.dataset.variant === variant)));
        if (video.hidden) displayVideo(card, true);
      } catch (error) {
        flash(errorMessage(error));
        void refresh();
      } finally {
        for (const control of [toggle, ...variants]) control.disabled = false;
      }
    }
    variants.forEach(choice => {
      choice.onclick = () => {
        const variant = choice.dataset.variant;
        if (variant === "raw" || variant === "processed") void view(variant);
      };
    });
    toggle.onclick = () => {
      if (video.hidden && !video.src) void view(must(card, ".ready").hidden ? "raw" : "processed");
      else displayVideo(card, video.hidden);
    };
    must<HTMLButtonElement>(card, "[data-sheet]").onclick = async () => {
      try { await loadMedia(must<HTMLImageElement>(modal, "img"), "sheet", sid); show("img", sid + " · 12 帧质检接触表"); }
      catch (error) { flash(errorMessage(error)); }
    };
    must<HTMLButtonElement>(card, "[data-audit]").onclick = () => {
      void run("qa", { shot_id: sid }, report => {
        renderGate2Readings(card, report);
        flash(sid + " 质检完成");
      });
    };
  });
  progress();

  function updateStatus(statuses: readonly ShotStatus[]): void {
    let count = 0;
    for (const card of cards) {
      const status = statuses.find(shot => shot.shot_id === card.dataset.shotCard);
      if (!status) continue;
      if (status.inbox) count++;
      const wire = find<HTMLButtonElement>(card, "[data-wireframe]");
      if (wire) wire.disabled = !status.wireframe;
      card.dataset.relay = String(status.relay_tail);
      must(card, ".ready").hidden = !status.processed;
      const patch = find<HTMLButtonElement>(card, '[data-job="clean-patch"]');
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
        const video = must<HTMLVideoElement>(card, "video");
        if (video.src) {
          video.pause();
          URL.revokeObjectURL(video.src);
          video.removeAttribute("src");
          video.load();
        }
        displayVideo(card, false);
        card.dataset.mediaKey = mediaKey;
      }
      must<HTMLButtonElement>(card, "[data-switch]").hidden = !status.inbox;
      if (status.qa) renderGate2Readings(card, status.qa);
      else {
        must(card, ".qa").hidden = true;
        must(card, "[data-sheet]").hidden = true;
      }
    }
    inboxCount = count;
    progress();
  }

  return { updateStatus };
}
