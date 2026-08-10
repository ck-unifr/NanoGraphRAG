import { useEffect } from "preact/hooks";

import type { ApiClientPort, BuildStatus } from "../api/types";

interface BuildPollingOptions {
  api: ApiClientPort;
  jobId: string | null;
  intervalMs: number;
  onUpdate: (status: BuildStatus) => void;
  onError?: (error: unknown) => void;
}

const terminalStates = new Set<BuildStatus["status"]>([
  "succeeded",
  "failed",
  "canceled",
]);
const HIDDEN_INTERVAL_MULTIPLIER = 4;
const MAX_BACKOFF_MULTIPLIER = 8;

export function useBuildPolling({
  api,
  jobId,
  intervalMs,
  onUpdate,
  onError,
}: BuildPollingOptions): void {
  useEffect(() => {
    if (jobId === null) {
      return;
    }

    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let controller: AbortController | undefined;
    let consecutiveFailures = 0;

    const delayMultiplier = (): number => {
      const visibilityMultiplier =
        document.visibilityState === "hidden" ? HIDDEN_INTERVAL_MULTIPLIER : 1;
      const backoffMultiplier = Math.min(2 ** consecutiveFailures, MAX_BACKOFF_MULTIPLIER);
      return Math.max(visibilityMultiplier, backoffMultiplier);
    };

    const schedule = (): void => {
      if (!disposed) {
        if (timer !== undefined) {
          clearTimeout(timer);
        }
        timer = setTimeout(poll, intervalMs * delayMultiplier());
      }
    };

    const poll = async (): Promise<void> => {
      timer = undefined;
      controller = new AbortController();
      try {
        const status = await api.getBuild(jobId, controller.signal);
        if (disposed) {
          return;
        }
        consecutiveFailures = 0;
        onUpdate(status);
        if (!terminalStates.has(status.status)) {
          schedule();
        }
      } catch (error) {
        if (disposed || (error instanceof DOMException && error.name === "AbortError")) {
          return;
        }
        consecutiveFailures += 1;
        onError?.(error);
        schedule();
      } finally {
        controller = undefined;
      }
    };

    const handleVisibilityChange = (): void => {
      if (timer !== undefined) {
        schedule();
      }
    };

    document.addEventListener("visibilitychange", handleVisibilityChange);
    void poll();
    return () => {
      disposed = true;
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      controller?.abort();
      if (timer !== undefined) {
        clearTimeout(timer);
      }
    };
  }, [api, intervalMs, jobId, onError, onUpdate]);
}
