/**
 * HTTP client.
 *
 * `credentials: "include"` on every call, because the session is an httpOnly
 * cookie the API sets -- there is no token for this code to hold, which is the
 * point: an XSS bug in any dependency cannot lift a credential that
 * JavaScript cannot read.
 */

import { mockFetch } from "./mock";

export const USE_MOCK = import.meta.env.VITE_API_MOCK === "1";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
    /** The response's `detail` when it is structured (a 409 clash, say). */
    readonly body: unknown = null,
  ) {
    super(detail);
    this.name = "ApiError";
  }

  /** True when the caller is simply not signed in, which is not an error. */
  get isUnauthenticated() {
    return this.status === 401;
  }

  get isForbidden() {
    return this.status === 403;
  }
}

async function readError(response: Response): Promise<ApiError> {
  try {
    const body = await response.json();
    if (typeof body?.detail === "string") return new ApiError(response.status, body.detail);
    if (typeof body?.detail?.message === "string") {
      return new ApiError(response.status, body.detail.message, body.detail);
    }
    return new ApiError(response.status, JSON.stringify(body), body);
  } catch {
    return new ApiError(response.status, response.statusText || `HTTP ${response.status}`);
  }
}

export async function request<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const doFetch = USE_MOCK ? mockFetch : fetch;
  const response = await doFetch(path, {
    ...init,
    credentials: "include",
    headers: {
      Accept: "application/json",
      ...(init.body instanceof FormData
        ? {}
        : init.body
          ? { "Content-Type": "application/json" }
          : {}),
      ...init.headers,
    },
  });

  if (!response.ok) {
    throw await readError(response);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** A download. Returns the blob and the filename the server suggested. */
export async function download(
  path: string,
): Promise<{ blob: Blob; filename: string }> {
  const doFetch = USE_MOCK ? mockFetch : fetch;
  const response = await doFetch(path, { credentials: "include" });
  if (!response.ok) {
    throw await readError(response);
  }
  const disposition = response.headers.get("content-disposition") ?? "";
  const match = /filename="?([^";]+)"?/.exec(disposition);
  return {
    blob: await response.blob(),
    filename: match?.[1] ?? path.split("/").pop() ?? "download.xlsx",
  };
}

export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}
