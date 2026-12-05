import type { RequestInsightKind, RequestInsightProxyStatus, RequestInsightSource } from '../../../shared/lib/request-insights';
export type SpanStoreAttributeValue = string | number | boolean | Array<null | undefined | string> | Array<null | undefined | number> | Array<null | undefined | boolean>;
export type SpanStoreAttributes = Record<string, SpanStoreAttributeValue>;
export type SpanStoreLink = {
    traceId: string;
    spanId: string;
    attributes?: SpanStoreAttributes;
};
export type SpanStoreEvent = {
    name: string;
    timestamp: number;
    attributes?: SpanStoreAttributes;
};
export type SpanStoreRecord = {
    name: string;
    timestamp: number;
    startTime?: number;
    durationMs?: number;
    status?: 'ok' | 'error';
    traceId?: string;
    spanId?: string;
    parentSpanId?: string;
    requestId?: string;
    requestInsightKind?: RequestInsightKind;
    requestInsightSource?: RequestInsightSource;
    requestInsightProxyStatus?: RequestInsightProxyStatus;
    htmlRequestId?: string;
    route?: string;
    url?: string;
    attributes?: SpanStoreAttributes;
    links?: SpanStoreLink[];
    events?: SpanStoreEvent[];
    error?: {
        type?: string;
        message?: string;
    };
};
export type LocalSpanParent = {
    traceId: string;
    spanId: string;
};
export type LocalSpanBatch = {
    spans: SpanStoreRecord[];
    droppedSpanCount: number;
};
type SpanRecorderForTest = (span: SpanStoreRecord) => void;
type LocalSpanSink = (span: SpanStoreRecord) => void;
type LocalSpanExporter = {
    isEnabled(): boolean;
    export(spans: readonly SpanStoreRecord[]): void;
};
export declare function setLocalSpanExporter(exporter: LocalSpanExporter | undefined): void;
export declare function runWithLocalSpanSink<T>(sink: LocalSpanSink, fn: () => T): T;
export declare function isLocalSpanSinkActive(): boolean;
export declare function recordSpan(record: Omit<SpanStoreRecord, 'timestamp'>): void;
export declare function recordSpans(spans: readonly SpanStoreRecord[]): void;
export declare function captureLocalSpanRecorder(): (spans: readonly SpanStoreRecord[]) => void;
export declare function setSpanRecorderForTest(recorder: SpanRecorderForTest | undefined): void;
export declare function isLocalSpanRecordingEnabled(): boolean;
export declare function isRequestInsightsEnabled(): boolean;
export {};
