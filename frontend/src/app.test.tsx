import { fireEvent, render, screen, waitFor } from "@testing-library/preact";

import { ApiClientError } from "./api/client";
import type {
  ApiClientPort,
  BuildStatus,
  GraphStatus,
  Readiness,
} from "./api/types";
import { App } from "./app";

const readiness: Readiness = {
  status: "ready",
  checks: {
    model_configured: true,
    queue_reachable: true,
    data_directory_readable: true,
    build_input_available: true,
    graph_backend_supported: true,
  },
};

const graph: GraphStatus = {
  availability: "ready",
  backend: "json",
  entity_count: 12,
  relationship_count: 17,
  active_build: null,
  error_code: null,
};

function makeApi(overrides: Partial<ApiClientPort> = {}): ApiClientPort {
  return {
    getReadiness: vi.fn().mockResolvedValue(readiness),
    getGraph: vi.fn().mockResolvedValue(graph),
    ask: vi.fn().mockResolvedValue({
      question: "版权问题",
      answer: "这是有图谱依据的回答。",
      sources: ["https://example.test/source"],
      context: { entity_count: 2, relationship_count: 1, truncated: false },
    }),
    createBuild: vi.fn().mockResolvedValue({
      job_id: "job-1",
      status: "queued",
      status_url: "/api/v1/builds/job-1",
    }),
    getBuild: vi.fn(),
    ...overrides,
  };
}

describe("App", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("opens on the usable question workflow and reports system state", async () => {
    render(<App api={makeApi()} />);

    expect(screen.getByRole("heading", { name: "NanoGraphRAG" })).toBeInTheDocument();
    expect(screen.getByLabelText("问题")).toBeInTheDocument();
    expect(await screen.findByText("12 个实体")).toBeInTheDocument();
    expect(screen.getByText("模型已配置")).toBeInTheDocument();
    expect(screen.getByText("队列正常")).toBeInTheDocument();
  });

  it("submits a question and renders sources as safe external links", async () => {
    const api = makeApi();
    render(<App api={api} />);

    fireEvent.input(screen.getByLabelText("问题"), { target: { value: "版权问题" } });
    fireEvent.click(screen.getByRole("button", { name: "提交问题" }));

    expect(await screen.findByText("这是有图谱依据的回答。")).toBeInTheDocument();
    const source = screen.getByRole("link", { name: "https://example.test/source" });
    expect(source).toHaveAttribute("target", "_blank");
    expect(source).toHaveAttribute("rel", "noreferrer noopener");
    expect(api.ask).toHaveBeenCalledWith("版权问题", expect.any(AbortSignal));
  });

  it("shows a stable API error without discarding the question", async () => {
    const api = makeApi({
      ask: vi.fn().mockRejectedValue(
        new ApiClientError({
          status: 409,
          code: "GRAPH_NOT_READY",
          message: "知识图谱尚不可用，请先完成构建。",
          requestId: "request-1",
          retryable: false,
        }),
      ),
    });
    render(<App api={api} />);

    fireEvent.input(screen.getByLabelText("问题"), { target: { value: "保留的问题" } });
    fireEvent.click(screen.getByRole("button", { name: "提交问题" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("知识图谱尚不可用");
    expect(screen.getByLabelText("问题")).toHaveValue("保留的问题");
  });

  it("restores an active build and refreshes graph state at completion", async () => {
    vi.useFakeTimers();
    const activeGraph: GraphStatus = {
      ...graph,
      active_build: { job_id: "job-1", status: "running" },
    };
    const completed: BuildStatus = {
      job_id: "job-1",
      status: "succeeded",
      created_at: null,
      started_at: null,
      finished_at: null,
      attempt: 1,
      report: {
        document_count: 1,
        chunk_count: 2,
        successful_chunks: 2,
        failed_chunks: 0,
        entity_count: 14,
        relationship_count: 20,
        warnings: [],
      },
      error: null,
    };
    const api = makeApi({
      getGraph: vi
        .fn()
        .mockResolvedValueOnce(activeGraph)
        .mockResolvedValue({ ...graph, entity_count: 14, relationship_count: 20 }),
      getBuild: vi.fn().mockResolvedValue(completed),
    });
    render(<App api={api} />);
    fireEvent.click(screen.getByRole("button", { name: "图谱与构建" }));

    await vi.runAllTimersAsync();

    expect(await screen.findByText("构建完成")).toBeInTheDocument();
    expect(screen.getByText("14")).toBeInTheDocument();
    expect(api.getGraph).toHaveBeenCalledTimes(2);
  });

  it("starts a configured build and surfaces duplicate-build conflicts", async () => {
    const api = makeApi({
      createBuild: vi.fn().mockRejectedValue(
        new ApiClientError({
          status: 409,
          code: "BUILD_ALREADY_ACTIVE",
          message: "已有构图任务正在执行。",
          requestId: "request-2",
          retryable: false,
        }),
      ),
    });
    render(<App api={api} />);
    fireEvent.click(screen.getByRole("button", { name: "图谱与构建" }));
    fireEvent.click(await screen.findByRole("button", { name: "构建或更新图谱" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("已有构图任务正在执行");
  });

  it("recovers build polling after navigating away from the graph view", async () => {
    const activeGraph: GraphStatus = {
      ...graph,
      active_build: { job_id: "job-1", status: "running" },
    };
    const getBuild = vi.fn(
      (_jobId: string, signal?: AbortSignal) =>
        new Promise<BuildStatus>((_resolve, reject) => {
          signal?.addEventListener("abort", () => {
            reject(new DOMException("aborted", "AbortError"));
          });
        }),
    );
    const api = makeApi({
      getGraph: vi.fn().mockResolvedValueOnce(graph).mockResolvedValue(activeGraph),
      getBuild,
    });
    render(<App api={api} />);
    fireEvent.click(screen.getByRole("button", { name: "图谱与构建" }));
    fireEvent.click(await screen.findByRole("button", { name: "构建或更新图谱" }));

    await waitFor(() => expect(getBuild).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "图谱问答" }));
    fireEvent.click(screen.getByRole("button", { name: "图谱与构建" }));

    await waitFor(() => expect(getBuild).toHaveBeenCalledTimes(2));
    expect(api.getGraph).toHaveBeenCalledTimes(2);
  });

  it("keeps readiness and graph failures independent", async () => {
    const api = makeApi({
      getReadiness: vi.fn().mockRejectedValue(new TypeError("offline")),
    });
    render(<App api={api} />);

    expect(await screen.findByText("系统状态暂时不可用")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("12 个实体")).toBeInTheDocument());
  });

  it("reports degraded model and queue checks independently", async () => {
    const api = makeApi({
      getReadiness: vi.fn().mockResolvedValue({
        ...readiness,
        status: "degraded",
        checks: { ...readiness.checks, model_configured: false, queue_reachable: false },
      }),
    });

    render(<App api={api} />);

    expect(await screen.findByText("模型未配置")).toBeInTheDocument();
    expect(screen.getByText("队列未就绪")).toBeInTheDocument();
  });

  it("does not render non-HTTP answer sources as links", async () => {
    const api = makeApi({
      ask: vi.fn().mockResolvedValue({
        question: "问题",
        answer: "回答",
        sources: ["javascript:alert(1)", "not a URL"],
        context: { entity_count: 1, relationship_count: 0, truncated: false },
      }),
    });
    render(<App api={api} />);

    fireEvent.input(screen.getByLabelText("问题"), { target: { value: "问题" } });
    fireEvent.click(screen.getByRole("button", { name: "提交问题" }));

    expect(await screen.findByText("回答", { selector: ".answer-content" })).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("shows a graph failure only in the graph workflow", async () => {
    const api = makeApi({ getGraph: vi.fn().mockRejectedValue(new TypeError("offline")) });
    render(<App api={api} />);

    fireEvent.click(screen.getByRole("button", { name: "图谱与构建" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("图谱状态暂时不可用");
  });
});
