import { render, waitFor } from "@testing-library/preact";

import type { ApiClientPort, BuildStatus } from "../api/types";
import { useBuildPolling } from "./useBuildPolling";

function Harness({
  api,
  jobId,
  onUpdate,
}: {
  api: ApiClientPort;
  jobId: string | null;
  onUpdate: (status: BuildStatus) => void;
}) {
  useBuildPolling({ api, jobId, intervalMs: 2000, onUpdate });
  return null;
}

function apiWithBuild(getBuild: ApiClientPort["getBuild"]): ApiClientPort {
  return {
    getReadiness: vi.fn(),
    getGraph: vi.fn(),
    ask: vi.fn(),
    createBuild: vi.fn(),
    getBuild,
  };
}

describe("useBuildPolling", () => {
  afterEach(() => {
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    vi.useRealTimers();
  });

  it("stops scheduling when a terminal status arrives", async () => {
    vi.useFakeTimers();
    const terminal: BuildStatus = {
      job_id: "job-1",
      status: "succeeded",
      created_at: null,
      started_at: null,
      finished_at: null,
      attempt: 1,
      report: null,
      error: null,
    };
    const getBuild = vi.fn().mockResolvedValue(terminal);
    const onUpdate = vi.fn();

    render(<Harness api={apiWithBuild(getBuild)} jobId="job-1" onUpdate={onUpdate} />);
    await vi.runAllTimersAsync();

    expect(getBuild).toHaveBeenCalledTimes(1);
    expect(onUpdate).toHaveBeenCalledWith(terminal);
  });

  it("cleans up its timer when the component unmounts", async () => {
    vi.useFakeTimers();
    const running: BuildStatus = {
      job_id: "job-1",
      status: "running",
      created_at: null,
      started_at: null,
      finished_at: null,
      attempt: 1,
      report: null,
      error: null,
    };
    const getBuild = vi.fn().mockResolvedValue(running);
    const rendered = render(
      <Harness api={apiWithBuild(getBuild)} jobId="job-1" onUpdate={vi.fn()} />,
    );
    await waitFor(() => expect(getBuild).toHaveBeenCalledTimes(1));

    rendered.unmount();
    await vi.advanceTimersByTimeAsync(10_000);

    expect(getBuild).toHaveBeenCalledTimes(1);
  });

  it("continues polling until a later terminal response", async () => {
    vi.useFakeTimers();
    const running: BuildStatus = {
      job_id: "job-1",
      status: "running",
      created_at: null,
      started_at: null,
      finished_at: null,
      attempt: 1,
      report: null,
      error: null,
    };
    const succeeded = { ...running, status: "succeeded" as const };
    const getBuild = vi.fn().mockResolvedValueOnce(running).mockResolvedValueOnce(succeeded);
    const onUpdate = vi.fn();

    render(<Harness api={apiWithBuild(getBuild)} jobId="job-1" onUpdate={onUpdate} />);
    await vi.runAllTimersAsync();

    expect(getBuild).toHaveBeenCalledTimes(2);
    expect(onUpdate).toHaveBeenLastCalledWith(succeeded);
  });

  it("reports a transient polling error and retries", async () => {
    vi.useFakeTimers();
    const terminal: BuildStatus = {
      job_id: "job-1",
      status: "failed",
      created_at: null,
      started_at: null,
      finished_at: null,
      attempt: 1,
      report: null,
      error: { code: "BUILD_FAILED", message: "failed", retryable: false },
    };
    const getBuild = vi.fn().mockRejectedValueOnce(new TypeError("offline")).mockResolvedValue(terminal);
    const onError = vi.fn();

    function ErrorHarness() {
      useBuildPolling({
        api: apiWithBuild(getBuild),
        jobId: "job-1",
        intervalMs: 2000,
        onUpdate: vi.fn(),
        onError,
      });
      return null;
    }

    render(<ErrorHarness />);
    await vi.runAllTimersAsync();

    expect(onError).toHaveBeenCalledTimes(1);
    expect(getBuild).toHaveBeenCalledTimes(2);
  });

  it("polls less often while the page is hidden", async () => {
    vi.useFakeTimers();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "hidden",
    });
    const running: BuildStatus = {
      job_id: "job-1",
      status: "running",
      created_at: null,
      started_at: null,
      finished_at: null,
      attempt: 1,
      report: null,
      error: null,
    };
    const succeeded = { ...running, status: "succeeded" as const };
    const getBuild = vi.fn().mockResolvedValueOnce(running).mockResolvedValueOnce(succeeded);

    render(<Harness api={apiWithBuild(getBuild)} jobId="job-1" onUpdate={vi.fn()} />);
    await vi.advanceTimersByTimeAsync(0);
    expect(getBuild).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(7_999);
    expect(getBuild).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(getBuild).toHaveBeenCalledTimes(2);
  });

  it("backs off transient errors and caps the delay", async () => {
    vi.useFakeTimers();
    const terminal: BuildStatus = {
      job_id: "job-1",
      status: "failed",
      created_at: null,
      started_at: null,
      finished_at: null,
      attempt: 1,
      report: null,
      error: { code: "BUILD_FAILED", message: "failed", retryable: false },
    };
    const getBuild = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("offline-1"))
      .mockRejectedValueOnce(new TypeError("offline-2"))
      .mockRejectedValueOnce(new TypeError("offline-3"))
      .mockRejectedValueOnce(new TypeError("offline-4"))
      .mockResolvedValue(terminal);

    render(<Harness api={apiWithBuild(getBuild)} jobId="job-1" onUpdate={vi.fn()} />);
    await vi.advanceTimersByTimeAsync(0);

    await vi.advanceTimersByTimeAsync(3_999);
    expect(getBuild).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(getBuild).toHaveBeenCalledTimes(2);

    await vi.advanceTimersByTimeAsync(7_999);
    expect(getBuild).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(getBuild).toHaveBeenCalledTimes(3);

    await vi.advanceTimersByTimeAsync(15_999);
    expect(getBuild).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(1);
    expect(getBuild).toHaveBeenCalledTimes(4);

    await vi.advanceTimersByTimeAsync(15_999);
    expect(getBuild).toHaveBeenCalledTimes(4);
    await vi.advanceTimersByTimeAsync(1);
    expect(getBuild).toHaveBeenCalledTimes(5);
  });

  it("does not request a status without a job id", () => {
    const getBuild = vi.fn();

    render(<Harness api={apiWithBuild(getBuild)} jobId={null} onUpdate={vi.fn()} />);

    expect(getBuild).not.toHaveBeenCalled();
  });

  it("aborts an in-flight request during cleanup", async () => {
    let observedSignal: AbortSignal | undefined;
    const getBuild = vi.fn((_jobId: string, signal?: AbortSignal) => {
      observedSignal = signal;
      return new Promise<BuildStatus>(() => undefined);
    });
    const rendered = render(
      <Harness api={apiWithBuild(getBuild)} jobId="job-1" onUpdate={vi.fn()} />,
    );
    await waitFor(() => expect(observedSignal).toBeDefined());

    rendered.unmount();

    expect(observedSignal?.aborted).toBe(true);
  });
});
