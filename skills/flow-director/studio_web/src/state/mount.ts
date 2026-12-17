import { bindCopy, bindInspector } from "../inspector/index.js";
import { createStudioClient } from "../job-drawer/client.js";
import { createJobDrawer } from "../job-drawer/index.js";
import { bindLocalExports } from "../local-exports/index.js";
import { bindSceneDraft } from "../scene-draft/index.js";
import { showMediaModal } from "../monitor-hud/qa-view.js";
import { bindModalControls, bindTimeline, boardPreferences, toastFor } from "../timeline/index.js";
import { readBoardBootstrap } from "../types/bootstrap.js";
import { all, errorMessage, must } from "../types/dom.js";

const mounted = new WeakSet<Document>();

/** Called exactly once by the inline classic entry, after Python's SSR markup. */
export function mountBoard(root: Document = document): void {
  if (mounted.has(root)) return;
  const view = root.defaultView;
  if (!view) return;
  const boot = readBoardBootstrap(root);
  const cards = all<HTMLElement>(root, "[data-shot-card]");
  if (root.body.dataset.project !== boot.project.id
      || cards.length !== boot.shots.length
      || cards.some((card, index) => card.dataset.shotCard !== boot.shots[index].id)) {
    throw new Error("Flow board markup does not match the bootstrap");
  }
  const modal = must<HTMLDialogElement>(root, "#modal");
  const prefs = boardPreferences(root, boot.project.id);
  const flash = toastFor(root);
  const client = createStudioClient(root, boot.studio);
  const show = (target: "img" | "video" | "pre", title: string) => showMediaModal(modal, target, title);

  bindTimeline(root, cards, prefs);
  const copy = bindCopy(root, flash);
  bindModalControls(root, modal, show);
  let refreshId = 0;
  const jobs = createJobDrawer({ root, cards, modal, client, refresh, flash, show });
  const inspector = bindInspector({ root, cards, modal, prefs, isStudio: client.enabled,
    isBusy: jobs.isBusy, run: jobs.run, loadMedia: client.loadMedia, copy, flash, show, refresh });
  mounted.add(root);
  if (client.enabled) root.body.classList.add("studio");
  bindSceneDraft(root, client, jobs.isBusy);
  if (!client.enabled) return;
  jobs.bindCloud();
  void refresh();
  view.addEventListener("focus", () => { void refresh(); });
  jobs.bindDock();
  bindLocalExports(root, client, boot.shots.map(shot => shot.id), jobs.isBusy, jobs.lockWrites);

  async function refresh(): Promise<void> {
    if (!client.enabled) return;
    const id = ++refreshId;
    try {
      const state = await client.state();
      if (id !== refreshId) return;
      inspector.updateStatus(state.shots);
      jobs.lockWrites(jobs.isBusy());
      if (!jobs.isBusy() && state.active_job.status === "running" && state.active_job.action !== "pack04") {
        void jobs.resume(state.active_job);
      }
    } catch (error) { flash(errorMessage(error)); }
  }
}
