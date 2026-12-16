import { all, find, must } from "../types/dom.js";

declare global {
  interface Window {
    __setTheme?: (theme: string) => void;
  }
}

export interface Preferences {
  read<T>(key: string, fallback: T): T;
  store<T>(key: string, value: T): void;
}

export function boardPreferences(root: Document, projectId: string): Preferences {
  const prefix = "flow-director:" + projectId + ":";
  return {
    store<T>(key: string, value: T): void {
      try { root.defaultView?.localStorage.setItem(prefix + key, JSON.stringify(value)); }
      catch { /* File storage may be disabled. */ }
    },
    read<T>(key: string, fallback: T): T {
      try {
        const raw = root.defaultView?.localStorage.getItem(prefix + key);
        if (raw == null) return fallback;
        return (JSON.parse(raw) as T | null) ?? fallback;
      } catch { return fallback; }
    },
  };
}

export function bindTimeline(root: Document, cards: readonly HTMLElement[], prefs: Preferences): void {
  const page = root.documentElement, body = root.body;
  const setTheme = (theme: string) => {
    page.dataset.theme = theme === "light" ? "light" : "dark";
    prefs.store("theme", page.dataset.theme);
  };
  window.__setTheme = setTheme;
  setTheme(new URLSearchParams(root.defaultView?.location.search).get("theme") || prefs.read<string>("theme", "dark"));
  must<HTMLButtonElement>(root, "#theme-toggle").onclick = () =>
    setTheme(page.dataset.theme === "light" ? "dark" : "light");

  const grid = must<HTMLButtonElement>(root, "#grid");
  const view = must<HTMLButtonElement>(root, "#view");
  const layout = (isGrid: boolean) => {
    body.classList.toggle("grid", isGrid);
    grid.setAttribute("aria-pressed", String(isGrid));
    view.setAttribute("aria-pressed", String(!isGrid));
    prefs.store("grid", isGrid);
  };
  layout(prefs.read("grid", false));
  grid.onclick = () => layout(true);
  view.onclick = () => layout(false);

  for (const button of all<HTMLButtonElement>(root, "[data-jump]")) {
    button.onclick = () => {
      const element = root.getElementById("shot-" + button.dataset.jump);
      if (!element || !cards.includes(element)) return;
      cards.forEach(card => card.classList.toggle("selected", card === element));
      element.scrollIntoView({ behavior: "smooth", block: "start" });
    };
  }
}

export function toastFor(root: Document): (text: string, delay?: number) => void {
  const toast = must(root, "#toast");
  let timer: ReturnType<typeof setTimeout> | undefined;
  return (text, delay = 4500) => {
    clearTimeout(timer);
    toast.textContent = text;
    toast.hidden = false;
    if (delay) timer = setTimeout(() => { toast.hidden = true; }, delay);
  };
}

export function bindModalControls(root: Document, modal: HTMLDialogElement,
  show: (target: "img" | "video" | "pre", title: string) => void): void {
  must<HTMLButtonElement>(root, "[data-close]").onclick = () => modal.close();
  must<HTMLButtonElement>(root, "[data-open]").onclick = () => show("pre", "PowerShell 离线制片流水线");
  modal.onclose = () => find<HTMLVideoElement>(modal, "video")?.pause();
}
