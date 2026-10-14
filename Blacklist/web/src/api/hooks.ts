/**
 * Data access. React Query handles the caching, retries and optimistic
 * updates that "saved as it is recorded" actually requires.
 */

import {
  useMutation,
  useQuery,
  useQueryClient,
  type UseMutationResult,
} from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";

import { ApiError, download, request, saveBlob } from "./client";
import type {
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
  admissionFiles: ["admission-files"] as const,
  runs: ["runs"] as const,
  jobs: ["jobs"] as const,
  queue: (runId: number | null) => ["review", "queue", runId] as const,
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
    onSuccess: () =>
      client.invalidateQueries({
        queryKey: kind === "blacklist" ? keys.blacklistFiles : keys.admissionFiles,
      }),
  });
}

export function useActivate() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (fileId: number) =>
      request<UploadedFile>(`/api/blacklist-files/${fileId}/activate`, {
        method: "POST",
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.blacklistFiles }),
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
  });
}

/**
 * With a run filter, that run's copy of the pair -- a pair can be flagged by
 * more than one run, and the filtered rail lists the one in its run.
 */
export function usePair(pairKey: string | null, runId: number | null = null) {
  return useQuery({
    // Extends keys.pair(), so invalidating that prefix still refetches this.
    queryKey: [...keys.pair(pairKey ?? ""), runId] as const,
    queryFn: () =>
      request<PairDetail>(
        runId === null
          ? `/api/review/pairs/${pairKey}`
          : `/api/review/pairs/${pairKey}?run_id=${runId}`,
      ),
    enabled: !!pairKey,
  });
}

export type RecordDecision = UseMutationResult<
  Decision,
  Error,
  { pairKey: string; verdict: Verdict; notes?: string | null },
  unknown
>;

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
    mutationFn: ({
      pairKey,
      verdict,
      notes,
    }: {
      pairKey: string;
      verdict: Verdict;
      notes?: string | null;
    }) =>
      request<Decision>(`/api/review/pairs/${pairKey}/decision`, {
        method: "PUT",
        body: JSON.stringify({ verdict, notes: notes ?? null }),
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

    // A dropped connection should not cost the reviewer the outcome.
    retry: 2,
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
export async function exportOutcomes(kind: OutcomeExport, runId: number | null) {
  if (runId !== null) return exportRun(runId, kind);
  const { blob, filename } = await download(`/api/outcomes/${kind}`);
  saveBlob(blob, filename);
}
