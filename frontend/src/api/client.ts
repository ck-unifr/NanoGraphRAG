import type {
  ActiveBuild,
  ApiClientPort,
  BuildFailure,
  BuildReport,
  BuildState,
  BuildStatus,
  BuildSubmission,
  GraphAvailability,
  GraphStatus,
  QuestionAnswer,
  QuestionContext,
  Readiness,
  ReadinessChecks,
  ReadinessStatus,
} from "./types";

type JsonObject = Record<string, unknown>;
type Parser<T> = (payload: unknown) => T;

interface ApiClientErrorOptions {
  status: number;
  code: string;
  message: string;
  requestId: string | null;
  retryable: boolean;
  details?: JsonObject | null;
}

class InvalidContractError extends Error {}

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly retryable: boolean;
  readonly details: JsonObject | null;

  constructor(options: ApiClientErrorOptions) {
    super(options.message);
    this.name = "ApiClientError";
    this.status = options.status;
    this.code = options.code;
    this.requestId = options.requestId;
    this.retryable = options.retryable;
    this.details = options.details ?? null;
  }
}

function object(value: unknown): JsonObject {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new InvalidContractError("Expected an object");
  }
  return value as JsonObject;
}

function string(value: unknown): string {
  if (typeof value !== "string") {
    throw new InvalidContractError("Expected a string");
  }
  return value;
}

function boolean(value: unknown): boolean {
  if (typeof value !== "boolean") {
    throw new InvalidContractError("Expected a boolean");
  }
  return value;
}

function integer(value: unknown): number {
  if (!Number.isInteger(value) || (value as number) < 0) {
    throw new InvalidContractError("Expected a non-negative integer");
  }
  return value as number;
}

function nullableString(value: unknown): string | null {
  return value === null ? null : string(value);
}

function stringArray(value: unknown): string[] {
  if (!Array.isArray(value)) {
    throw new InvalidContractError("Expected an array");
  }
  return value.map(string);
}

function enumValue<T extends string>(value: unknown, allowed: readonly T[]): T {
  if (typeof value !== "string" || !(allowed as readonly string[]).includes(value)) {
    throw new InvalidContractError("Unexpected enum value");
  }
  return value as T;
}

const readinessStates = ["ready", "degraded"] as const satisfies readonly ReadinessStatus[];
const graphStates = ["absent", "empty", "ready", "error"] as const satisfies readonly GraphAvailability[];
const buildStates = [
  "queued",
  "running",
  "succeeded",
  "failed",
  "canceled",
  "unknown",
] as const satisfies readonly BuildState[];

function parseReadinessChecks(payload: unknown): ReadinessChecks {
  const value = object(payload);
  return {
    model_configured: boolean(value.model_configured),
    queue_reachable: boolean(value.queue_reachable),
    data_directory_readable: boolean(value.data_directory_readable),
    build_input_available: boolean(value.build_input_available),
    graph_backend_supported: boolean(value.graph_backend_supported),
  };
}

function parseReadiness(payload: unknown): Readiness {
  const value = object(payload);
  return {
    status: enumValue(value.status, readinessStates),
    checks: parseReadinessChecks(value.checks),
  };
}

function parseActiveBuild(payload: unknown): ActiveBuild | null {
  if (payload === null) {
    return null;
  }
  const value = object(payload);
  return {
    job_id: string(value.job_id),
    status: enumValue(value.status, buildStates),
  };
}

function parseGraph(payload: unknown): GraphStatus {
  const value = object(payload);
  return {
    availability: enumValue(value.availability, graphStates),
    backend: string(value.backend),
    entity_count: integer(value.entity_count),
    relationship_count: integer(value.relationship_count),
    active_build: parseActiveBuild(value.active_build),
    error_code: nullableString(value.error_code),
  };
}

function parseQuestionContext(payload: unknown): QuestionContext {
  const value = object(payload);
  return {
    entity_count: integer(value.entity_count),
    relationship_count: integer(value.relationship_count),
    truncated: boolean(value.truncated),
  };
}

function parseQuestion(payload: unknown): QuestionAnswer {
  const value = object(payload);
  return {
    question: string(value.question),
    answer: string(value.answer),
    sources: stringArray(value.sources),
    context: parseQuestionContext(value.context),
  };
}

function parseBuildSubmission(payload: unknown): BuildSubmission {
  const value = object(payload);
  return {
    job_id: string(value.job_id),
    status: enumValue(value.status, ["queued"] as const),
    status_url: string(value.status_url),
  };
}

function parseBuildReport(payload: unknown): BuildReport | null {
  if (payload === null) {
    return null;
  }
  const value = object(payload);
  return {
    document_count: integer(value.document_count),
    chunk_count: integer(value.chunk_count),
    successful_chunks: integer(value.successful_chunks),
    failed_chunks: integer(value.failed_chunks),
    entity_count: integer(value.entity_count),
    relationship_count: integer(value.relationship_count),
    warnings: stringArray(value.warnings),
  };
}

function parseBuildFailure(payload: unknown): BuildFailure | null {
  if (payload === null) {
    return null;
  }
  const value = object(payload);
  return {
    code: string(value.code),
    message: string(value.message),
    retryable: boolean(value.retryable),
  };
}

function parseBuild(payload: unknown): BuildStatus {
  const value = object(payload);
  return {
    job_id: string(value.job_id),
    status: enumValue(value.status, buildStates),
    created_at: nullableString(value.created_at),
    started_at: nullableString(value.started_at),
    finished_at: nullableString(value.finished_at),
    attempt: integer(value.attempt),
    report: parseBuildReport(value.report),
    error: parseBuildFailure(value.error),
  };
}

function requestId(response: Response): string | null {
  return response.headers.get("X-Request-ID");
}

function invalidResponse(response: Response): ApiClientError {
  return new ApiClientError({
    status: response.status,
    code: "INVALID_RESPONSE",
    message: "服务返回了无法识别的响应。",
    requestId: requestId(response),
    retryable: false,
  });
}

function errorFromPayload(response: Response, payload: unknown): ApiClientError {
  try {
    const wrapper = object(payload);
    const error = object(wrapper.error);
    return new ApiClientError({
      status: response.status,
      code: string(error.code),
      message: string(error.message),
      requestId: string(error.request_id),
      retryable: boolean(error.retryable),
      details:
        error.details === null || error.details === undefined ? null : object(error.details),
    });
  } catch (error) {
    if (!(error instanceof InvalidContractError)) {
      throw error;
    }
    return new ApiClientError({
      status: response.status,
      code: "HTTP_ERROR",
      message: "服务请求未能完成。",
      requestId: requestId(response),
      retryable: response.status === 429 || response.status >= 500,
    });
  }
}

export class ApiClient implements ApiClientPort {
  constructor(private readonly fetcher: typeof fetch = globalThis.fetch.bind(globalThis)) {}

  getReadiness(): Promise<Readiness> {
    return this.request("/api/v1/health/ready", {}, parseReadiness, [503]);
  }

  getGraph(): Promise<GraphStatus> {
    return this.request("/api/v1/graph", {}, parseGraph);
  }

  ask(question: string, signal?: AbortSignal): Promise<QuestionAnswer> {
    const requestSignal = signal === undefined ? {} : { signal };
    return this.request(
      "/api/v1/questions",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question }),
        ...requestSignal,
      },
      parseQuestion,
    );
  }

  createBuild(): Promise<BuildSubmission> {
    return this.request("/api/v1/builds", { method: "POST" }, parseBuildSubmission);
  }

  getBuild(jobId: string, signal?: AbortSignal): Promise<BuildStatus> {
    const requestSignal = signal === undefined ? {} : { signal };
    return this.request(
      `/api/v1/builds/${encodeURIComponent(jobId)}`,
      requestSignal,
      parseBuild,
    );
  }

  private async request<T>(
    path: string,
    init: RequestInit,
    parser: Parser<T>,
    acceptedErrorStatuses: readonly number[] = [],
  ): Promise<T> {
    let response: Response;
    try {
      response = await this.fetcher(path, init);
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") {
        throw error;
      }
      throw new ApiClientError({
        status: 0,
        code: "NETWORK_ERROR",
        message: "无法连接到服务。",
        requestId: null,
        retryable: true,
      });
    }

    let payload: unknown;
    try {
      payload = await response.json();
    } catch {
      if (!response.ok && !acceptedErrorStatuses.includes(response.status)) {
        throw errorFromPayload(response, null);
      }
      throw invalidResponse(response);
    }

    if (!response.ok && !acceptedErrorStatuses.includes(response.status)) {
      throw errorFromPayload(response, payload);
    }

    try {
      return parser(payload);
    } catch (error) {
      if (!(error instanceof InvalidContractError)) {
        throw error;
      }
      throw invalidResponse(response);
    }
  }
}
