import {
  AlertCircle,
  CheckCircle2,
  Clock3,
  Database,
  LoaderCircle,
  MessageSquareText,
  Network,
  Play,
  Send,
  Server,
  XCircle,
} from "lucide-preact";
import type { ComponentChildren, JSX } from "preact";
import { useCallback, useEffect, useRef, useState } from "preact/hooks";

import { ApiClient, ApiClientError } from "./api/client";
import type {
  ApiClientPort,
  BuildState,
  BuildStatus,
  GraphStatus,
  QuestionAnswer,
  Readiness,
} from "./api/types";
import { useBuildPolling } from "./hooks/useBuildPolling";

type View = "question" | "graph";

const defaultApi = new ApiClient();
const terminalBuildStates = new Set<BuildState>(["succeeded", "failed", "canceled"]);

interface AppProps {
  api?: ApiClientPort;
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiClientError ? error.message : fallback;
}

function safeExternalUrl(source: string): string | null {
  try {
    const url = new URL(source);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

function StatusItem({
  ok,
  children,
  icon,
}: {
  ok: boolean;
  children: ComponentChildren;
  icon: ComponentChildren;
}) {
  return (
    <span class={`status-item ${ok ? "status-ok" : "status-warn"}`}>
      {icon}
      {children}
    </span>
  );
}

function ErrorNotice({ message }: { message: string }) {
  return (
    <div class="notice notice-error" role="alert">
      <AlertCircle aria-hidden="true" size={18} />
      <span>{message}</span>
    </div>
  );
}

function QuestionView({ api }: { api: ApiClientPort }) {
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<QuestionAnswer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const request = useRef<AbortController | null>(null);

  useEffect(
    () => () => {
      request.current?.abort();
    },
    [],
  );

  const submit = async (event: JSX.TargetedSubmitEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault();
    const normalized = question.trim();
    if (normalized.length === 0 || submitting) {
      return;
    }

    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setSubmitting(true);
    setError(null);
    try {
      setAnswer(await api.ask(normalized, controller.signal));
    } catch (caught) {
      if (!(caught instanceof DOMException && caught.name === "AbortError")) {
        setError(errorMessage(caught, "问答请求暂时无法完成。"));
      }
    } finally {
      if (request.current === controller) {
        request.current = null;
        setSubmitting(false);
      }
    }
  };

  const sources = answer?.sources
    .map((label) => ({ label, href: safeExternalUrl(label) }))
    .filter((source): source is { label: string; href: string } => source.href !== null);

  return (
    <section class="workspace" aria-labelledby="question-title">
      <div class="section-heading">
        <div>
          <h2 id="question-title">图谱问答</h2>
          <p>回答由当前知识图谱中的实体、关系和原始来源共同约束。</p>
        </div>
      </div>

      <form class="question-form" onSubmit={(event) => void submit(event)}>
        <label for="question">问题</label>
        <textarea
          id="question"
          name="question"
          rows={5}
          maxLength={2000}
          value={question}
          onInput={(event) => setQuestion(event.currentTarget.value)}
        />
        <div class="form-actions">
          <span class="character-count">{question.length} / 2000</span>
          <button
            class="button button-primary"
            type="submit"
            disabled={submitting || question.trim().length === 0}
            aria-label="提交问题"
          >
            {submitting ? (
              <LoaderCircle class="spin" aria-hidden="true" size={18} />
            ) : (
              <Send aria-hidden="true" size={18} />
            )}
            {submitting ? "正在查询" : "提交问题"}
          </button>
        </div>
      </form>

      {error !== null && <ErrorNotice message={error} />}

      {answer !== null && (
        <article class="answer" aria-live="polite">
          <header>
            <h3>回答</h3>
            <span>
              {answer.context.entity_count} 个实体 · {answer.context.relationship_count} 条关系
            </span>
          </header>
          <p class="answer-content">{answer.answer}</p>
          {sources !== undefined && sources.length > 0 && (
            <div class="sources">
              <h4>来源</h4>
              <ul>
                {sources.map((source) => (
                  <li key={source.href}>
                    <a href={source.href} target="_blank" rel="noreferrer noopener">
                      {source.label}
                    </a>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </article>
      )}
    </section>
  );
}

function buildLabel(status: BuildState): string {
  const labels: Record<BuildState, string> = {
    queued: "等待构建",
    running: "正在构建",
    succeeded: "构建完成",
    failed: "构建失败",
    canceled: "构建已取消",
    unknown: "正在确认构建状态",
  };
  return labels[status];
}

function BuildStateIcon({ status }: { status: BuildState }) {
  if (status === "succeeded") {
    return <CheckCircle2 aria-hidden="true" size={20} />;
  }
  if (status === "failed" || status === "canceled") {
    return <XCircle aria-hidden="true" size={20} />;
  }
  return <Clock3 aria-hidden="true" size={20} />;
}

function GraphView({
  api,
  graph,
  graphError,
  refreshGraph,
}: {
  api: ApiClientPort;
  graph: GraphStatus | null;
  graphError: string | null;
  refreshGraph: () => Promise<void>;
}) {
  const [pollJobId, setPollJobId] = useState<string | null>(null);
  const [build, setBuild] = useState<BuildStatus | null>(null);
  const [buildError, setBuildError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (graph?.active_build !== null && graph?.active_build !== undefined) {
      setPollJobId(graph.active_build.job_id);
    }
  }, [graph?.active_build]);

  const onBuildUpdate = useCallback(
    (status: BuildStatus) => {
      setBuild(status);
      setBuildError(status.error?.message ?? null);
      if (terminalBuildStates.has(status.status)) {
        setPollJobId(null);
        void refreshGraph();
      }
    },
    [refreshGraph],
  );

  const onPollingError = useCallback((caught: unknown) => {
    setBuildError(errorMessage(caught, "暂时无法获取构建状态，将继续重试。"));
  }, []);

  useBuildPolling({
    api,
    jobId: pollJobId,
    intervalMs: 2000,
    onUpdate: onBuildUpdate,
    onError: onPollingError,
  });

  const startBuild = async (): Promise<void> => {
    if (submitting || pollJobId !== null) {
      return;
    }
    setSubmitting(true);
    setBuildError(null);
    try {
      const result = await api.createBuild();
      setBuild({
        job_id: result.job_id,
        status: result.status,
        created_at: null,
        started_at: null,
        finished_at: null,
        attempt: 0,
        report: null,
        error: null,
      });
      setPollJobId(result.job_id);
      await refreshGraph();
    } catch (caught) {
      setBuildError(errorMessage(caught, "构建任务暂时无法启动。"));
    } finally {
      setSubmitting(false);
    }
  };

  const activeState = build?.status ?? graph?.active_build?.status ?? null;
  const building = pollJobId !== null || activeState === "queued" || activeState === "running";

  return (
    <section class="workspace" aria-labelledby="graph-title">
      <div class="section-heading section-heading-actions">
        <div>
          <h2 id="graph-title">图谱与构建</h2>
          <p>构建输入和存储位置由服务端配置控制，浏览器不能覆盖。</p>
        </div>
        <button
          type="button"
          class="button button-primary"
          onClick={() => void startBuild()}
          disabled={submitting || building}
          aria-label="构建或更新图谱"
        >
          {submitting || building ? (
            <LoaderCircle class="spin" aria-hidden="true" size={18} />
          ) : (
            <Play aria-hidden="true" size={18} />
          )}
          构建或更新图谱
        </button>
      </div>

      {graphError !== null && <ErrorNotice message={graphError} />}
      {buildError !== null && <ErrorNotice message={buildError} />}

      <div class="metrics" aria-live="polite">
        <div class="metric">
          <span>实体</span>
          <strong>{graph?.entity_count ?? "-"}</strong>
        </div>
        <div class="metric">
          <span>关系</span>
          <strong>{graph?.relationship_count ?? "-"}</strong>
        </div>
        <div class="metric">
          <span>存储后端</span>
          <strong>{graph?.backend ?? "-"}</strong>
        </div>
        <div class="metric">
          <span>图谱状态</span>
          <strong>{graph?.availability ?? "-"}</strong>
        </div>
      </div>

      {activeState !== null && (
        <div class={`build-state build-state-${activeState}`} aria-live="polite">
          <BuildStateIcon status={activeState} />
          <div>
            <strong>{buildLabel(activeState)}</strong>
            <span>任务 {build?.job_id ?? graph?.active_build?.job_id}</span>
          </div>
        </div>
      )}

      {build?.report !== null && build?.report !== undefined && (
        <div class="build-report">
          <h3>本次构建</h3>
          <dl>
            <div>
              <dt>文档</dt>
              <dd>{build.report.document_count}</dd>
            </div>
            <div>
              <dt>分块</dt>
              <dd>{build.report.chunk_count}</dd>
            </div>
            <div>
              <dt>成功分块</dt>
              <dd>{build.report.successful_chunks}</dd>
            </div>
            <div>
              <dt>失败分块</dt>
              <dd>{build.report.failed_chunks}</dd>
            </div>
          </dl>
        </div>
      )}
    </section>
  );
}

export function App({ api = defaultApi }: AppProps) {
  const [view, setView] = useState<View>("question");
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [readinessError, setReadinessError] = useState(false);
  const [graph, setGraph] = useState<GraphStatus | null>(null);
  const [graphError, setGraphError] = useState<string | null>(null);

  const refreshGraph = useCallback(async () => {
    try {
      setGraph(await api.getGraph());
      setGraphError(null);
    } catch (caught) {
      setGraphError(errorMessage(caught, "图谱状态暂时不可用。"));
    }
  }, [api]);

  useEffect(() => {
    let disposed = false;
    void api
      .getReadiness()
      .then((result) => {
        if (!disposed) {
          setReadiness(result);
          setReadinessError(false);
        }
      })
      .catch(() => {
        if (!disposed) {
          setReadinessError(true);
        }
      });
    void refreshGraph();
    return () => {
      disposed = true;
    };
  }, [api, refreshGraph]);

  return (
    <div class="app-shell">
      <header class="app-header">
        <div class="header-inner">
          <div class="brand">
            <Database aria-hidden="true" size={24} />
            <h1>NanoGraphRAG</h1>
          </div>
          <nav class="view-switcher" aria-label="工作区">
            <button
              type="button"
              class={view === "question" ? "active" : ""}
              aria-pressed={view === "question"}
              onClick={() => setView("question")}
            >
              <MessageSquareText aria-hidden="true" size={17} />
              图谱问答
            </button>
            <button
              type="button"
              class={view === "graph" ? "active" : ""}
              aria-pressed={view === "graph"}
              onClick={() => setView("graph")}
            >
              <Network aria-hidden="true" size={17} />
              图谱与构建
            </button>
          </nav>
        </div>
      </header>

      <div class="status-band">
        <div class="status-inner">
          {readinessError ? (
            <StatusItem ok={false} icon={<AlertCircle aria-hidden="true" size={16} />}>
              系统状态暂时不可用
            </StatusItem>
          ) : (
            <>
              <StatusItem
                ok={readiness?.checks.model_configured === true}
                icon={<Server aria-hidden="true" size={16} />}
              >
                {readiness?.checks.model_configured === true ? "模型已配置" : "模型未配置"}
              </StatusItem>
              <StatusItem
                ok={readiness?.checks.queue_reachable === true}
                icon={<Network aria-hidden="true" size={16} />}
              >
                {readiness?.checks.queue_reachable === true ? "队列正常" : "队列未就绪"}
              </StatusItem>
            </>
          )}
          <StatusItem
            ok={graph?.availability === "ready"}
            icon={<Database aria-hidden="true" size={16} />}
          >
            {graph === null ? "正在读取图谱" : `${graph.entity_count} 个实体`}
          </StatusItem>
        </div>
      </div>

      <main>
        {view === "question" ? (
          <QuestionView api={api} />
        ) : (
          <GraphView
            api={api}
            graph={graph}
            graphError={graphError}
            refreshGraph={refreshGraph}
          />
        )}
      </main>
    </div>
  );
}
