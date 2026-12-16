import { all, errorMessage, find, must } from "../types/dom.js";
import { isCloudAction, isDockAction, type ActionInputs, type ActiveJob, type BoardAction,
  type BoardResult, type CloudAction, type CloudStatus, type JobAction, type JobResult,
  type ResultFor, type RunAction, type RunningJob } from "../types/protocol.js";
import type { StudioClient } from "./client.js";

export interface JobDrawerOptions {
  root: Document;
  cards: readonly HTMLElement[];
  modal: HTMLDialogElement;
  client: StudioClient;
  refresh: () => Promise<void>;
  flash: (text: string, delay?: number) => void;
  show: (target: "img" | "video" | "pre", title: string) => void;
}

export function createJobDrawer(options: JobDrawerOptions) {
  const { root, cards, modal, client, refresh, flash, show } = options;
  const view = root.defaultView;
  const jobBar = must(root, "#job-bar");
  const approved = must<HTMLButtonElement>(root, '[data-action="approve"]').disabled;
  let busy = false;

  function lockWrites(locked: boolean): void {
    busy = locked;
    const selectors = "[data-job],[data-action],[data-audit],[data-save],[data-arc-save]";
    for (const button of all<HTMLButtonElement>(root, selectors)) {
      const card = button.closest<HTMLElement>("article");
      const job = button.dataset.job;
      const needsMedia = button.hasAttribute("data-audit") || (!!job && job !== "render-pack" && job !== "rig-preview");
      button.disabled = locked || (button.dataset.action === "approve" && approved)
        || (needsMedia && !card?.dataset.mediaKey)
        || (button.hasAttribute("data-save") && !!card?.classList.contains("invalid"));
    }
  }

  async function track(initial: RunningJob): Promise<JobResult> {
    const started = performance.now();
    let job: ActiveJob = initial;
    jobBar.hidden = false;
    do {
      const pct = job.progress_pct ?? 0;
      must(jobBar, "span").textContent = job.action + " · " + (job.stage || "queued");
      must<HTMLProgressElement>(jobBar, "progress").value = pct;
      must(jobBar, "output").textContent = pct + "% · " + ((performance.now() - started) / 1000).toFixed(1) + " s";
      jobBar.classList.toggle("bad", job.status === "failed");
      if (job.status === "failed") throw new Error(job.error);
      if (job.status === "succeeded") return job.result;
      await new Promise<void>(resolve => setTimeout(resolve, 180));
      job = await client.job(job.job_id);
    } while (true);
  }

  async function locked(task: () => Promise<void>): Promise<void> {
    if (busy) return flash("当前任务仍在运行");
    lockWrites(true);
    try { await task(); }
    catch (error) { flash(errorMessage(error), 8500); }
    finally {
      lockWrites(false);
      await refresh();
    }
  }

  const run: RunAction = async <A extends BoardAction>(action: A, data: ActionInputs[A],
    onSuccess: (result: ResultFor<A>) => void | Promise<void>) => {
    await locked(async () => {
      // The result stays correlated with the submitted action across the server's job envelope.
      const result = action === "approve" ? await client.write("approve", data as ActionInputs["approve"])
        : action === "watermark" ? await client.write("watermark", data as ActionInputs["watermark"])
        : await track(await client.submit(action as JobAction, data as ActionInputs[JobAction]));
      await onSuccess(result as ResultFor<A>);
    });
  };

  async function delivered(action: BoardAction, result: BoardResult): Promise<void> {
    if (action === "approve") { view?.location.reload(); return; }
    if (action === "preview" || action === "making-of") {
      const video = must<HTMLVideoElement>(modal, "video");
      await client.loadMedia(video, action);
      show("video", action === "preview" ? "2s 极速预览成片" : "一鱼两吃 · 分屏幕后花絮");
      if (action === "making-of") {
        try { await video.play(); }
        catch (error) { if (!error || typeof error !== "object" || !("name" in error) || error.name !== "NotAllowedError") throw error; }
      }
    } else {
      const path = "path" in result ? result.path : undefined;
      flash(path ? "已交付 · " + path : action + " 已完成", 8500);
    }
  }

  function resume(job: RunningJob): Promise<void> {
    return locked(async () => delivered(job.action, await track(job)));
  }

  function bindDock(): void {
    for (const button of all<HTMLButtonElement>(root, "[data-action]")) {
      button.onclick = () => {
        const action = button.dataset.action;
        if (!isDockAction(action)) return;
        if (action === "approve") {
          if (!view?.confirm("确认批准本页 Gate 0 报价并回写工程单？")) return;
          const data: ActionInputs["approve"] = {};
          if (root.body.dataset.high === "1") {
            if (!view.confirm("本次超过单次积分阈值。请再次确认高额报价。")) return;
            data.double_confirmed = true;
          }
          void run(action, data, result => delivered(action, result));
          return;
        }
        if (action === "making-of") {
          const ref = find(root, 'article.selected[data-media-key]:not([data-media-key=""])')
            || cards.find(card => card.dataset.mediaKey);
          const data: ActionInputs["making-of"] = {};
          if (ref?.dataset.shotCard) data.reference_shot_id = ref.dataset.shotCard;
          void run(action, data, result => delivered(action, result));
          return;
        }
        void run(action, {}, result => delivered(action, result));
      };
    }
  }

  function bindCloud(): void {
    const toggle = must<HTMLButtonElement>(root, "#cloud-toggle"), cloud = must(root, "#cloud");
    const secret = must<HTMLInputElement>(root, "#secret");
    let cloudBusy = false;

    function cloudState(state: CloudStatus): void {
      toggle.classList.toggle("connected", state.connected);
      must(root, "#cloud-status").textContent = state.connected
        ? state.gpu_tier + " · " + state.remote_host + " → " + state.listen_url + (state.drive_synced ? " · Drive 已连接" : "")
        : (state.drive_synced ? "Drive 已同步 · 已请求释放实例" : "本机未连接");
      must<HTMLButtonElement>(root, "[data-cloud=connect]").disabled = state.connected;
      for (const button of all<HTMLButtonElement>(root, "[data-cloud=disconnect],[data-cloud=teardown]")) {
        button.disabled = !state.connected;
      }
    }

    async function manageCloud(action?: CloudAction): Promise<void> {
      if (cloudBusy) return;
      if (action === "teardown" && !view?.confirm("确认停止 ComfyUI、同步 Drive 并销毁 GPU 实例？")) return;
      cloudBusy = true;
      try {
        if (action === "connect") {
          const token = secret.value.trim();
          secret.value = "";
          const remoteUrl = must<HTMLInputElement>(root, "#tunnel").value.trim();
          cloudState(await client.cloudAction({ action, remote_url: remoteUrl, token }));
        } else if (action === "export-bundle") {
          const result = await client.exportCloudBundle();
          flash("已导出 · " + result.notebook, 9500);
        } else {
          cloudState(await (action ? client.cloudAction({ action }) : client.cloudStatus()));
        }
      } catch (error) {
        flash(errorMessage(error), 8000);
        if (action === "teardown") cloudState({ connected: false });
      } finally { cloudBusy = false; }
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
    for (const button of all<HTMLButtonElement>(root, "[data-cloud]")) {
      button.onclick = () => {
        if (isCloudAction(button.dataset.cloud)) void manageCloud(button.dataset.cloud);
      };
    }
    void manageCloud();
  }

  return { run, isBusy: () => busy, lockWrites, resume, bindDock, bindCloud };
}
