/**
 * Data access. React Query handles the caching, retries and optimistic
 * updates that "saved as it is recorded" actually requires.
 */

import {
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
  type UseMutationResult,
} from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";

import { ApiError, download, request, saveBlob } from "./client";
import type {
  BlacklistStatus,
  CycleSummary,
  Decision,
  FilePreview,
  Job,
  PairDetail,
  ReviewQueue,
  Role,
  Run,
  Session,
  UploadedFile,
  Verdict,
} from "./types";

/** Where anyone not signed in is sent, and where signing out lands. */
export const SIGN_IN_PATH = "/signin";

export const keys = {
  session: ["session"] as const,
  blacklistFiles: ["blacklist-files"] as const,
  blacklistStatus: ["blacklist-status"] as const,
  admissionFiles: ["admission-files"] as const,
  runs: ["runs"] as const,
  jobs: ["jobs"] as const,
  queue: (runId: number | null) => ["review", "queue", runId] as const,
  cycle: ["review", "cycle"] as const,
  pair: (pairKey: string) => ["review", "pair", pairKey] as const,
};

// ---------------------------------------------------------------------------
// Session
// ---------------------------------------------------------------------------

export function useSession() {
  return useQuery({
    queryKey: keys.session,
    queryFn: () => request<Session>("/api/auth/me"),
    // 401 is the normal state for a visitor, not a failure to retry.
    retry: (count, error) =>
      !(error instanceof ApiError && error.isUnauthenticated) && count < 2,
    staleTime: 60_000,
  });
}

/**
 * Which identity provider the API is configured with. "entra" means sign-in
 * is a redirect to Microsoft; anything else ("dev", or "mock" in the fixture
 * API) means the development form.
 */
export function useAuthProvider() {
  return useQuery({
    queryKey: ["auth-provider"],
    queryFn: () =>
      request<{ auth_provider: string }>("/api/health").then((h) => h.auth_provider),
    staleTime: Infinity,
  });
}

/** Where the browser goes to start a Microsoft sign-in; the API redirects on. */
export const ENTRA_LOGIN_PATH = "/api/auth/login";

export function useDevSignIn() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ email, roles }: { email: string; roles: Role[] }) =>
      request<Session>("/api/auth/callback", {
        method: "POST",
        headers: { "X-Dev-Email": email, "X-Dev-Roles": roles.join(",") },
      }),
    onSuccess: (session) => {
      client.setQueryData(keys.session, session);
      client.invalidateQueries();
    },
  });
}

/** Choose, or change, the single role this session acts under. */
export function useSelectRole() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (role: Role) =>
      request<Session>("/api/auth/select-role", {
        method: "POST",
        body: JSON.stringify({ role }),
      }),
    onSuccess: (session) => {
      client.setQueryData(keys.session, session);
      // Everything else was fetched under the previous role, or under none.
      client.invalidateQueries();
    },
  });
}

export function useSignOut() {
  const client = useQueryClient();
  const navigate = useNavigate();
  return useMutation({
    mutationFn: () => request<void>("/api/auth/logout", { method: "POST" }),
    onSuccess: () => {
      // Replace, so Back does not return to a screen that would only bounce
      // to sign-in again.
      navigate(SIGN_IN_PATH, { replace: true });
      client.clear();
    },
  });
}

// ---------------------------------------------------------------------------
// Files
// ---------------------------------------------------------------------------

export function useFiles(kind: "blacklist" | "admission", enabled: boolean) {
  return useQuery({
    queryKey: kind === "blacklist" ? keys.blacklistFiles : keys.admissionFiles,
    queryFn: () => request<UploadedFile[]>(`/api/${kind}-files`),
    enabled,
  });
}

export function useUpload(kind: "blacklist" | "admission") {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return request<UploadedFile>(`/api/${kind}-files`, {
        method: "POST",
        body: form,
      });
    },
    onSuccess: () => {
      client.invalidateQueries({
        queryKey: kind === "blacklist" ? keys.blacklistFiles : keys.admissionFiles,
      });
      // A classified upload replaces the active file.
      if (kind === "blacklist") client.invalidateQueries({ queryKey: keys.blacklistStatus });
    },
  });
}

/** Not used by the screens since an upload is active at once; kept for the endpoint. */
export function useActivate() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (fileId: number) =>
      request<UploadedFile>(`/api/blacklist-files/${fileId}/activate`, {
        method: "POST",
      }),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: keys.blacklistFiles });
      client.invalidateQueries({ queryKey: keys.blacklistStatus });
    },
  });
}

/**
 * Which classified-list version is active. Polled, because the change that
 * matters is made by someone else -- a Blacklist Owner -- while the Admission
 * Team has the app open.
 */
export function useBlacklistStatus(enabled: boolean) {
  return useQuery({
    queryKey: keys.blacklistStatus,
    queryFn: () => request<BlacklistStatus>("/api/blacklist-status"),
    enabled,
    refetchInterval: 60_000,
  });
}

/** Withdraw an upload made by mistake. The server keeps the record; the lists drop it. */
export function useDeleteFile(kind: "blacklist" | "admission") {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (fileId: number) =>
      request<void>(`/api/${kind}-files/${fileId}`, { method: "DELETE" }),
    onSuccess: () => {
      client.invalidateQueries({
        queryKey: kind === "blacklist" ? keys.blacklistFiles : keys.admissionFiles,
      });
      if (kind === "blacklist") client.invalidateQueries({ queryKey: keys.blacklistStatus });
    },
  });
}

export function usePreview(
  kind: "blacklist" | "admission",
  fileId: number | null,
) {
  return useQuery({
    queryKey: ["preview", kind, fileId],
    queryFn: () => request<FilePreview>(`/api/${kind}-files/${fileId}/preview`),
    enabled: fileId !== null,
  });
}

export async function downloadFile(path: string) {
  const { blob, filename } = await download(path);
  saveBlob(blob, filename);
}

// ---------------------------------------------------------------------------
// Runs
// ---------------------------------------------------------------------------

export function useRuns(enabled = true) {
  return useQuery({
    queryKey: keys.runs,
    queryFn: () => request<Run[]>("/api/runs"),
    enabled,
  });
}

export function useJobs(enabled = true) {
  return useQuery({
    queryKey: keys.jobs,
    queryFn: () => request<Job[]>("/api/jobs"),
    enabled,
    // Polled only while something is in flight; a settled queue stops.
    refetchInterval: (query) => {
      const jobs = query.state.data;
      const busy = jobs?.some((j) => j.state === "queued" || j.state === "running");
      return busy ? 1500 : false;
    },
  });
}

export function useStartRun() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (admissionFileId: number) =>
      request<Job>("/api/runs", {
        method: "POST",
        body: JSON.stringify({ admission_file_id: admissionFileId }),
      }),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: keys.jobs });
      client.invalidateQueries({ queryKey: keys.runs });
    },
  });
}

// ---------------------------------------------------------------------------
// Review
// ---------------------------------------------------------------------------

export function useQueueData(runId: number | null, enabled: boolean) {
  const client = useQueryClient();
  return useQuery({
    queryKey: keys.queue(runId),
    queryFn: () =>
      request<ReviewQueue>(
        runId === null ? "/api/review/queue" : `/api/review/queue?run_id=${runId}`,
      ),
    enabled,
    // The rail must reflect an outcome the moment it is recorded, so this is
    // never served stale.
    staleTime: 0,
    // Colleagues' decisions too: refreshed every 30 seconds while the page is
    // visible, and on coming back to it -- but not while a save of this
    // reviewer's is in flight, whose optimistic mark it would briefly undo.
    refetchInterval: () => (client.isMutating() ? false : REVIEW_REFRESH_MS),
    refetchOnWindowFocus: true,
  });
}

/**
 * Every match of the open applicant, best first.
 *
 * With a run filter, that run's copy of each pair -- a pair can be flagged by
 * more than one run, and the filtered rail lists the one in its run.
 */
export function usePairs(
  pairKeys: string[],
  runId: number | null = null,
  /**
   * The newest screening the queue knows of. A pair keeps its key across
   * screenings -- a classified entry moving between the Greylist and the
   * Blacklist does not change it -- so without this a new screening would
   * leave the open match showing its old list and no change alert.
   */
  latestRunId: number | null = null,
) {
  return useQueries({
    queries: pairKeys.map((pairKey) => ({
      // Extends keys.pair(), so invalidating that prefix still refetches this.
      queryKey: [...keys.pair(pairKey), runId, latestRunId] as const,
      // As for the queue: a decision or a change alert must never be served stale.
      staleTime: 0,
      // A colleague's decision on an open match shows up while it is read.
      refetchInterval: REVIEW_REFRESH_MS,
      refetchOnWindowFocus: true,
      queryFn: () =>
        request<PairDetail>(
          runId === null
            ? `/api/review/pairs/${pairKey}`
            : `/api/review/pairs/${pairKey}?run_id=${runId}`,
        ),
    })),
  });
}

export interface DecisionInput {
  pairKey: string;
  verdict: Verdict;
  notes?: string | null;
  /** The decision_version the screen showed; the save is refused if it moved. */
  expectedVersion?: number;
}

export type RecordDecision = UseMutationResult<Decision, Error, DecisionInput, unknown>;

/** How often an open review screen picks up colleagues' decisions. */
export const REVIEW_REFRESH_MS = 30_000;

/**
 * Record an outcome.
 *
 * There is no save button anywhere in this app: calling this *is* the save.
 * The rail and the open pair are updated before the request resolves so the
 * reviewer is never waiting on the network to move on, and rolled back with
 * the error surfaced if it fails -- an outcome must never appear recorded
 * when it is not.
 */
export function useRecordDecision(runId: number | null): RecordDecision {
  const client = useQueryClient();

  return useMutation({
    mutationFn: ({ pairKey, verdict, notes, expectedVersion }: DecisionInput) =>
      request<Decision>(`/api/review/pairs/${pairKey}/decision`, {
        method: "PUT",
        body: JSON.stringify({
          verdict,
          notes: notes ?? null,
          ...(expectedVersion === undefined ? {} : { expected_version: expectedVersion }),
        }),
      }),

    onMutate: async ({ pairKey, verdict }) => {
      await client.cancelQueries({ queryKey: keys.queue(runId) });
      const previousQueue = client.getQueryData<ReviewQueue>(keys.queue(runId));

      client.setQueryData<ReviewQueue>(keys.queue(runId), (old) => {
        if (!old) return old;
        const wasDecided = old.pairs.find((p) => p.pair_key === pairKey)?.verdict;
        return {
          ...old,
          // Changing an existing outcome must not inflate the count.
          decided: old.decided + (wasDecided ? 0 : 1),
          pairs: old.pairs.map((p) =>
            p.pair_key === pairKey ? { ...p, verdict } : p,
          ),
        };
      });

      return { previousQueue };
    },

    onError: (_error, _vars, context) => {
      if (context?.previousQueue) {
        client.setQueryData(keys.queue(runId), context.previousQueue);
      }
    },

    onSettled: (_data, _error, { pairKey }) => {
      // Refetched rather than patched, because the server owns the outcome
      // history and the authoritative timestamp.
      client.invalidateQueries({ queryKey: keys.pair(pairKey) });
      client.invalidateQueries({ queryKey: keys.queue(runId) });
      client.invalidateQueries({ queryKey: keys.runs });
    },

    // A dropped connection should not cost the reviewer the outcome. A
    // refusal (a clash, a missing note) is an answer, not a failure: retrying
    // it would only be refused again.
    retry: (count, error) =>
      count < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
  });
}

/** The current review cycle and what a new one would archive. */
export function useCycle(enabled: boolean) {
  return useQuery({
    queryKey: keys.cycle,
    queryFn: () => request<CycleSummary>("/api/review/cycle"),
    enabled,
    // The warning must count what is there now, including a colleague's work.
    staleTime: 0,
  });
}

/**
 * Archive the current cycle and start an empty one, for the whole team.
 * `runIds` are the runs the warning listed: the server refuses if a run
 * landed since, so nothing is archived that nobody was warned about.
 */
export function useStartCycle() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ reason, runIds }: { reason: string; runIds: number[] }) =>
      request<CycleSummary>("/api/review/cycle", {
        method: "POST",
        body: JSON.stringify({ reason, run_ids: runIds }),
      }),
    onSettled: () => {
      // The queue, every pair, the runs and the cycle all changed.
      client.invalidateQueries();
    },
  });
}

export interface BulkPassResult {
  passed: string[];
  /** Pair key to why it was left alone: "not_found", "not_low", "blacklist" or "decided". */
  skipped: Record<string, string>;
}

/**
 * Pass many Low matches in one request. The server passes only Low matches
 * still without an outcome, so a stale list cannot overwrite anyone's Fail.
 */
export function useBulkPass(runId: number | null) {
  const client = useQueryClient();
  const query = runId === null ? "" : `?run_id=${runId}`;
  return useMutation({
    mutationFn: (pairKeys: string[]) =>
      request<BulkPassResult>(`/api/review/bulk-pass${query}`, {
        method: "POST",
        body: JSON.stringify({ pair_keys: pairKeys }),
      }),
    onSettled: (data) => {
      for (const key of data?.passed ?? []) {
        client.invalidateQueries({ queryKey: keys.pair(key) });
      }
      client.invalidateQueries({ queryKey: keys.queue(runId) });
      client.invalidateQueries({ queryKey: keys.runs });
    },
  });
}

/**
 * The three downloads a run can produce. They are genuinely different files,
 * and the distinction matters: `pending` is the worklist and omits anything
 * already decided, so it is the wrong file to reach for when you want the
 * result.
 */
export type RunExport = "pending" | "reviewed" | "confirmed";

const EXPORT_PATH: Record<RunExport, (runId: number) => string> = {
  pending: (id) => `/api/runs/${id}/export`,
  reviewed: (id) => `/api/runs/${id}/reviewed`,
  confirmed: (id) => `/api/runs/${id}/confirmed`,
};

export async function exportRun(runId: number, kind: RunExport) {
  const { blob, filename } = await download(EXPORT_PATH[kind](runId));
  saveBlob(blob, filename);
}

export type OutcomeExport = "reviewed" | "confirmed";

/**
 * An outcome file for one run, or -- with runId null -- for every run, each
 * pair listed once. The latter matches the review queue's "All runs" view.
 */
/**
 * The final result of every applicant reviewed so far. With dates
 * (YYYY-MM-DD, inclusive), only those whose review was finished in that range.
 */
export async function exportApplicantResults(from?: string, to?: string) {
  const params = new URLSearchParams();
  if (from) params.set("from", from);
  if (to) params.set("to", to);
  const query = params.toString();
  const { blob, filename } = await download(
    query ? `/api/review/results?${query}` : "/api/review/results",
  );
  saveBlob(blob, filename);
}

export async function exportOutcomes(kind: OutcomeExport, runId: number | null) {
  if (runId !== null) return exportRun(runId, kind);
  const { blob, filename } = await download(`/api/outcomes/${kind}`);
  saveBlob(blob, filename);
}
