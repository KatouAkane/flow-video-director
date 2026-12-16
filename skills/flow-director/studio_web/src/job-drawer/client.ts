import type { ActionInputs, ActiveJob, CloudRequest, CloudStatus, JobAction, MediaKind,
  MediaVariant, RunningJob, SaveReceipt, StudioState } from "../types/protocol.js";

export type MediaLoader = (target: HTMLImageElement | HTMLMediaElement, kind: MediaKind,
  shotId?: string, variant?: MediaVariant) => Promise<void>;

/** Only the local, same-origin Studio receives its per-page token. */
export function createStudioClient(root: Document, allowStudio: boolean) {
  const view = root.defaultView;
  const token = root.querySelector<HTMLMetaElement>('meta[name="flow-token"]')?.content ?? "";
  const enabled = Boolean(allowStudio && token && /^https?:$/.test(view?.location.protocol ?? ""));

  async function request(route: string, data?: object): Promise<Response> {
    if (!enabled || !view) throw new Error("离线导演板不连接 Studio");
    const headers: Record<string, string> = { "X-Flow-Token": token };
    const options: RequestInit = { headers };
    if (data) {
      options.method = "POST";
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(data);
    }
    const res = await view.fetch("/api/" + route, options);
    if (!res.ok) {
      const value: unknown = await res.json();
      const message = value && typeof value === "object" && "error" in value ? value.error : null;
      throw new Error(typeof message === "string" && message ? message : "请求失败");
    }
    return res;
  }

  async function json<T>(route: string, data?: object): Promise<T> {
    // All routes below are constants or derive a single encoded identifier.
    return await (await request(route, data)).json() as T;
  }

  const loadMedia: MediaLoader = async (target, kind, sid, variant) => {
    let route: string = kind + (sid ? "?shot_id=" + encodeURIComponent(sid) : "");
    if (variant) route += (sid ? "&" : "?") + "variant=" + variant;
    const blob = await (await request(route)).blob();
    if (target.src.startsWith("blob:")) URL.revokeObjectURL(target.src);
    target.src = URL.createObjectURL(blob);
  };

  return {
    enabled,
    state: () => json<StudioState>("state"),
    job: (jobId: string) => json<ActiveJob>("job?job_id=" + encodeURIComponent(jobId)),
    submit<A extends JobAction>(action: A, data: ActionInputs[A]) {
      return json<RunningJob>("job", { action, ...data });
    },
    write<A extends "approve" | "watermark">(action: A, data: ActionInputs[A]) {
      return json<SaveReceipt>(action, data);
    },
    cloudStatus: () => json<CloudStatus>("colab"),
    cloudAction: (data: Exclude<CloudRequest, { action: "export-bundle" }>) => json<CloudStatus>("colab", data),
    exportCloudBundle: () => json<{ notebook: string }>("colab", { action: "export-bundle" }),
    loadMedia,
  };
}

export type StudioClient = ReturnType<typeof createStudioClient>;
