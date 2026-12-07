import type {
  SanitizeOptions,
  SessionCreateResponse,
  SessionSanitizeResponse,
} from "./types";

export class ApiError extends Error {
  code: string;
  status: number;

  constructor(message: string, code = "API_ERROR", status = 400) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

async function parseErrorResponse(resp: Response): Promise<never> {
  let message = `HTTP ${resp.status}`;
  let code = "API_ERROR";
  try {
    const body = await resp.json();
    if (body?.detail) {
      if (typeof body.detail === "string") {
        message = body.detail;
      } else {
        message = body.detail.message || message;
        code = body.detail.code || code;
      }
    }
  } catch {
    // ignore JSON parse failure
  }
  throw new ApiError(message, code, resp.status);
}

export async function createSession(
  file: File,
  alphaThreshold = 0.65,
  maxImageAlpha = 0.85,
  password?: string
): Promise<SessionCreateResponse> {
  const form = new FormData();
  form.append("file", file);
  if (password) {
    form.append("password", password);
  }
  const resp = await fetch(
    `/api/v1/sessions?alpha_threshold=${encodeURIComponent(alphaThreshold)}&max_image_alpha=${encodeURIComponent(maxImageAlpha)}`,
    { method: "POST", body: form }
  );
  if (!resp.ok) {
    await parseErrorResponse(resp);
  }
  return resp.json();
}

export async function fetchSessionPdfBytes(
  sessionId: string,
  kind: "original" | "xray" | "sanitized",
  opts?: { alpha?: number; maxImageAlpha?: number; includeOcr?: boolean; wipeAfterDownload?: boolean }
): Promise<Uint8Array> {
  let url = `/api/v1/sessions/${encodeURIComponent(sessionId)}/${kind}`;
  if (kind === "xray") {
    const params = new URLSearchParams({
      alpha_threshold: String(opts?.alpha ?? 0.65),
      max_image_alpha: String(opts?.maxImageAlpha ?? 0.85),
      include_ocr_protected: String(opts?.includeOcr ?? false),
    });
    url += `?${params.toString()}`;
  } else if (kind === "sanitized") {
    url += `?wipe_after_download=${String(opts?.wipeAfterDownload ?? false)}`;
  }
  const resp = await fetch(url);
  if (!resp.ok) {
    await parseErrorResponse(resp);
  }
  const buf = await resp.arrayBuffer();
  return new Uint8Array(buf);
}

export async function runSanitizeSession(
  sessionId: string,
  options: SanitizeOptions
): Promise<SessionSanitizeResponse> {
  const resp = await fetch(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/sanitize`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(options),
    }
  );
  if (!resp.ok) {
    await parseErrorResponse(resp);
  }
  return resp.json();
}

export async function fetchReportExport(
  sessionId: string,
  format: "json" | "markdown" | "csv",
  alphaThreshold = 0.05
): Promise<string> {
  const resp = await fetch(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/report?format=${format}&alpha_threshold=${alphaThreshold}`
  );
  if (!resp.ok) {
    await parseErrorResponse(resp);
  }
  return resp.text();
}

export async function wipeSession(sessionId: string): Promise<void> {
  await fetch(`/api/v1/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
}

export async function runBatchSanitize(
  files: File[],
  options: SanitizeOptions
): Promise<Blob> {
  const form = new FormData();
  for (const f of files) {
    form.append("files", f);
  }
  form.append("options_json", JSON.stringify(options));
  const resp = await fetch("/api/v1/batch/sanitize", {
    method: "POST",
    body: form,
  });
  if (!resp.ok) {
    await parseErrorResponse(resp);
  }
  return resp.blob();
}
