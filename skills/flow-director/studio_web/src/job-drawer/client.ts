import type { ActionInputs, ActiveJob, CloudRequest, CloudStatus, JobAction, MediaKind,
  MediaVariant, RunningJob, SaveReceipt, StudioState } from "../types/protocol.js";

export type MediaLoader = (target: HTMLImageElement | HTMLMediaElement, kind: MediaKind,
  shotId?: string, variant?: MediaVariant) => Promise<void>;

/** Only the local, same-origin Studio receives its per-page token. */
export function createStudioClient(root: Document, allowStudio: boolean) {
  const view = root.defaultView;
  const token = root.querySelector<HTMLMetaElement>('meta[name="flow-token"]')?.content ?? "";
  const enabled = Boolean(allowStudio && token && /^https?:$/.test(view?.location.protocol ?? ""));

  async function request(route: string, data?: object, strictLocal = false, writeMotion = false): Promise<Response> {
    if (!enabled || !view) throw new Error("离线导演板不连接 Studio");
    const headers: Record<string, string> = { "X-Flow-Token": token };
    const options: RequestInit = { headers };
    if (strictLocal) Object.assign(options, { mode: "same-origin", redirect: "error", cache: "no-store" });
    if (data) {
      options.method = writeMotion ? "PATCH" : "POST";
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(data);
    }
    const res = await view.fetch("/api/" + route, options);
    if (!res.ok) {
      const value: unknown = await res.json();
      const message = value && typeof value === "object" && "error" in value ? value.error : null;
      const reason = typeof message === "string" && message ? message : "请求失败";
      throw new Error(strictLocal && !/^[a-z][a-z0-9_]{1,64}$/.test(reason) ? "local_request_failed" : reason);
    }
    return res;
  }

  async function json<T>(route: string, data?: object): Promise<T> {
    // All routes below are constants or derive a single encoded identifier.
    return await (await request(route, data)).json() as T;
  }

  async function localJson(route: string, data?: object): Promise<unknown> {
    return await (await request(route, data, true)).json();
  }

  async function localZip(intent: string, revision: string): Promise<Blob> {
    const res = await request("f1/manual", { op: "export", intent, revision }, true);
    const length = res.headers.get("Content-Length") ?? "";
    const n = Number(length);
    if (res.headers.get("Content-Type") !== "application/zip" || !/^\d{1,8}$/.test(length)
        || n < 22 || n > 16 * 1024 * 1024) throw new Error("invalid_local_zip");
    const blob = await res.blob();
    const prefix = new Uint8Array(await blob.slice(0, 4).arrayBuffer());
    if (blob.size !== n || [0x50, 0x4b, 3, 4].some((v, i) => prefix[i] !== v)) throw new Error("invalid_local_zip");
    return blob;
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
    motion: async (data: object, write: boolean): Promise<unknown> => (await request("scene-motion", data, true, write)).json(),
    localExports: {
      f1Preview: (shotIds: string[]) => localJson("f1/manual", { op: "preview", purpose: "manual_ingredients", shot_ids: shotIds }),
      f1Confirm: (intent: string, revision: string, challenge?: string) => localJson("f1/manual",
        { op: "confirm", intent, revision, ...(challenge === undefined ? {} : { challenge }) }),
      f1Download: localZip,
      pvReview: (planId: string) => localJson("pv", { op: "review", plan_id: planId }),
      pvMaterialize: (planId: string, reviewId: string, snapshot: string) => localJson("pv", {
        op: "materialize", plan_id: planId, review_id: reviewId, snapshot_sha256: snapshot, confirmation: "materialize-local-pv",
      }),
      pvJob: (jobId: string) => {
        if (!/^[a-f0-9]{24}$/.test(jobId)) throw new Error("invalid_pv_job");
        return localJson("job?job_id=" + encodeURIComponent(jobId));
      },
    },
    loadMedia,
  };
}

export type StudioClient = ReturnType<typeof createStudioClient>;
