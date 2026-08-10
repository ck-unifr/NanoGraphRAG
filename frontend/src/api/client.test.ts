import { ApiClient } from "./client";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", "X-Request-ID": "request-1" },
  });
}

describe("ApiClient", () => {
  it("accepts degraded readiness as capability data", async () => {
    const fetcher = vi.fn().mockResolvedValue(
      jsonResponse(
        {
          status: "degraded",
          checks: {
            model_configured: false,
            queue_reachable: true,
            data_directory_readable: true,
            build_input_available: false,
            graph_backend_supported: true,
          },
        },
        503,
      ),
    );

    const result = await new ApiClient(fetcher as typeof fetch).getReadiness();

    expect(result.status).toBe("degraded");
    expect(result.checks.model_configured).toBe(false);
  });

  it("maps the server error envelope without exposing an arbitrary body", async () => {
    const fetcher = vi.fn().mockResolvedValue(
      jsonResponse(
        {
          error: {
            code: "GRAPH_NOT_READY",
            message: "知识图谱尚不可用，请先完成构建。",
            request_id: "request-1",
            retryable: false,
            details: null,
          },
        },
        409,
      ),
    );

    const promise = new ApiClient(fetcher as typeof fetch).ask("问题");

    await expect(promise).rejects.toMatchObject({
      name: "ApiClientError",
      status: 409,
      code: "GRAPH_NOT_READY",
      requestId: "request-1",
      retryable: false,
    });
  });

  it("classifies malformed success JSON", async () => {
    const fetcher = vi.fn().mockResolvedValue(
      new Response("not-json", { status: 200, headers: { "X-Request-ID": "request-2" } }),
    );

    await expect(new ApiClient(fetcher as typeof fetch).getGraph()).rejects.toEqual(
      expect.objectContaining({
        code: "INVALID_RESPONSE",
        retryable: false,
        requestId: "request-2",
      }),
    );
  });

  it("classifies a network failure as retryable", async () => {
    const fetcher = vi.fn().mockRejectedValue(new TypeError("offline"));

    await expect(new ApiClient(fetcher as typeof fetch).getGraph()).rejects.toEqual(
      expect.objectContaining({
        code: "NETWORK_ERROR",
        retryable: true,
      }),
    );
  });

  it("creates a build without serializing client parameters", async () => {
    const fetcher = vi.fn().mockResolvedValue(
      jsonResponse({
        job_id: "job-1",
        status: "queued",
        status_url: "/api/v1/builds/job-1",
      }, 202),
    );

    await new ApiClient(fetcher as typeof fetch).createBuild();

    expect(fetcher).toHaveBeenCalledWith(
      "/api/v1/builds",
      expect.objectContaining({ method: "POST" }),
    );
    expect(fetcher.mock.calls[0]?.[1]).not.toHaveProperty("body");
  });

  it("rejects a success payload that violates the expected contract", async () => {
    const fetcher = vi.fn().mockResolvedValue(jsonResponse({ availability: "ready" }));

    await expect(new ApiClient(fetcher as typeof fetch).getGraph()).rejects.toMatchObject({
      code: "INVALID_RESPONSE",
    });
  });

  it("parses a complete graph response including an active build", async () => {
    const fetcher = vi.fn().mockResolvedValue(
      jsonResponse({
        availability: "error",
        backend: "json",
        entity_count: 0,
        relationship_count: 0,
        active_build: { job_id: "job-1", status: "running" },
        error_code: "GRAPH_READ_FAILED",
      }),
    );

    await expect(new ApiClient(fetcher as typeof fetch).getGraph()).resolves.toEqual({
      availability: "error",
      backend: "json",
      entity_count: 0,
      relationship_count: 0,
      active_build: { job_id: "job-1", status: "running" },
      error_code: "GRAPH_READ_FAILED",
    });
  });

  it("parses graph null fields", async () => {
    const fetcher = vi.fn().mockResolvedValue(
      jsonResponse({
        availability: "empty",
        backend: "json",
        entity_count: 0,
        relationship_count: 0,
        active_build: null,
        error_code: null,
      }),
    );

    await expect(new ApiClient(fetcher as typeof fetch).getGraph()).resolves.toMatchObject({
      active_build: null,
      error_code: null,
    });
  });

  it("serializes a question and parses grounded context", async () => {
    const fetcher = vi.fn().mockResolvedValue(
      jsonResponse({
        question: "问题",
        answer: "回答",
        sources: ["https://example.test/a", "https://example.test/b"],
        context: { entity_count: 3, relationship_count: 2, truncated: true },
      }),
    );
    const signal = new AbortController().signal;

    const result = await new ApiClient(fetcher as typeof fetch).ask("问题", signal);

    expect(result.context).toEqual({ entity_count: 3, relationship_count: 2, truncated: true });
    expect(fetcher).toHaveBeenCalledWith(
      "/api/v1/questions",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ question: "问题" }),
        signal,
      }),
    );
  });

  it("parses successful and failed build details", async () => {
    const succeeded = jsonResponse({
      job_id: "job-1",
      status: "succeeded",
      created_at: null,
      started_at: "2026-08-10T01:00:00Z",
      finished_at: "2026-08-10T01:01:00Z",
      attempt: 1,
      report: {
        document_count: 2,
        chunk_count: 4,
        successful_chunks: 3,
        failed_chunks: 1,
        entity_count: 9,
        relationship_count: 7,
        warnings: ["one chunk failed"],
      },
      error: null,
    });
    const failed = jsonResponse({
      job_id: "job-2",
      status: "failed",
      created_at: "2026-08-10T01:00:00Z",
      started_at: null,
      finished_at: null,
      attempt: 2,
      report: null,
      error: { code: "BUILD_FAILED", message: "构建失败。", retryable: false },
    });
    const fetcher = vi.fn().mockResolvedValueOnce(succeeded).mockResolvedValueOnce(failed);
    const client = new ApiClient(fetcher as typeof fetch);

    const first = await client.getBuild("job/1");
    const second = await client.getBuild("job-2", new AbortController().signal);

    expect(first.report?.warnings).toEqual(["one chunk failed"]);
    expect(second.error).toEqual({
      code: "BUILD_FAILED",
      message: "构建失败。",
      retryable: false,
    });
    expect(fetcher.mock.calls[0]?.[0]).toBe("/api/v1/builds/job%2F1");
  });

  it("uses a stable fallback for malformed HTTP error responses", async () => {
    const fetcher = vi.fn().mockResolvedValue(
      new Response("<html>upstream failed</html>", {
        status: 502,
        headers: { "X-Request-ID": "request-3" },
      }),
    );

    await expect(new ApiClient(fetcher as typeof fetch).getGraph()).rejects.toMatchObject({
      code: "HTTP_ERROR",
      message: "服务请求未能完成。",
      requestId: "request-3",
      retryable: true,
    });
  });

  it("preserves structured error details", async () => {
    const fetcher = vi.fn().mockResolvedValue(
      jsonResponse(
        {
          error: {
            code: "VALIDATION_ERROR",
            message: "请求内容不符合接口约束。",
            request_id: "request-4",
            retryable: false,
            details: { field: "question" },
          },
        },
        422,
      ),
    );

    await expect(new ApiClient(fetcher as typeof fetch).ask("问题")).rejects.toMatchObject({
      details: { field: "question" },
    });
  });

  it("does not convert an intentional abort into a network error", async () => {
    const aborted = new DOMException("aborted", "AbortError");
    const fetcher = vi.fn().mockRejectedValue(aborted);

    await expect(new ApiClient(fetcher as typeof fetch).getGraph()).rejects.toBe(aborted);
  });

  it("rejects negative counters and unexpected enum values", async () => {
    const negative = jsonResponse({
      availability: "ready",
      backend: "json",
      entity_count: -1,
      relationship_count: 0,
      active_build: null,
      error_code: null,
    });
    const unexpected = jsonResponse({
      availability: "corrupt",
      backend: "json",
      entity_count: 0,
      relationship_count: 0,
      active_build: null,
      error_code: null,
    });
    const fetcher = vi.fn().mockResolvedValueOnce(negative).mockResolvedValueOnce(unexpected);
    const client = new ApiClient(fetcher as typeof fetch);

    await expect(client.getGraph()).rejects.toMatchObject({ code: "INVALID_RESPONSE" });
    await expect(client.getGraph()).rejects.toMatchObject({ code: "INVALID_RESPONSE" });
  });
});
