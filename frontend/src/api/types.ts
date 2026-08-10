import type { components } from "./schema";

type Schemas = components["schemas"];

export type Readiness = Schemas["ReadinessResponse"];
export type ReadinessChecks = Schemas["ReadinessChecksResponse"];
export type ReadinessStatus = Readiness["status"];

export type ActiveBuild = Schemas["ActiveBuildResponse"];
export type BuildState = ActiveBuild["status"];
export type BuildSubmission = Schemas["BuildCreateResponse"];
export type BuildFailure = Schemas["BuildFailureResponse"];
export type BuildReport = Schemas["BuildReportResponse"];
export type BuildStatus = Schemas["BuildStatusResponse"];

export type GraphStatus = Schemas["GraphStatusResponse"];
export type GraphAvailability = GraphStatus["availability"];

export type QuestionAnswer = Schemas["QuestionResponse"];
export type QuestionContext = Schemas["QuestionContextResponse"];

export interface ApiClientPort {
  getReadiness(): Promise<Readiness>;
  getGraph(): Promise<GraphStatus>;
  ask(question: string, signal?: AbortSignal): Promise<QuestionAnswer>;
  createBuild(): Promise<BuildSubmission>;
  getBuild(jobId: string, signal?: AbortSignal): Promise<BuildStatus>;
}
