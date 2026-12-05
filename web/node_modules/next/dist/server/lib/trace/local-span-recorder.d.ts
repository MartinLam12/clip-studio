import type { AttributeValue, Span, SpanContext, SpanOptions } from 'next/dist/compiled/@opentelemetry/api';
import { isLocalSpanRecordingEnabled, isLocalSpanSinkActive, type SpanStoreRecord, type LocalSpanParent } from './span-store';
export { isLocalSpanRecordingEnabled } from './span-store';
type LocalSpanAttributes = Partial<Record<string, AttributeValue | undefined>>;
type LocalSpanOptions = {
    name: string;
    attributes?: LocalSpanAttributes;
    links?: SpanOptions['links'];
    startTime?: SpanOptions['startTime'];
    traceId?: string;
    spanId?: string;
    parentSpanId?: string;
    delegateSpan?: Span;
    publicParentSpan?: Span;
    isolateOpenTelemetry?: boolean;
};
type TraceLocalSpanOptions = Omit<LocalSpanOptions, 'traceId' | 'spanId' | 'parentSpanId' | 'delegateSpan' | 'publicParentSpan' | 'isolateOpenTelemetry'> & {
    parentSpan?: Span | null;
};
export declare function createLocalSpanId(excludedId?: string): string;
export declare function createLocalSpan({ name, attributes, links, startTime, traceId, spanId, parentSpanId, delegateSpan, publicParentSpan, isolateOpenTelemetry, }: LocalSpanOptions): Span;
export declare function getActiveLocalSpan(): Span | undefined;
export declare function getLocalParentSpan(publicContext: SpanContext | undefined): Span | undefined;
export declare function getOpenTelemetrySpan(span: Span): Span | undefined;
export declare function reparentLocalSpans(parent: LocalSpanParent, spans: readonly SpanStoreRecord[]): SpanStoreRecord[];
export declare function isLocalRecordingSpan(span: Span): boolean;
export declare function isOpenTelemetryIsolatedSpan(span: Span): boolean;
export declare function withLocalSpan<T>(span: Span, fn: () => T, publicContext?: SpanContext): T;
/**
 * Records an async operation without replacing or exporting through the active
 * OpenTelemetry context. Nested Next.js spans remain in the local trace.
 */
export declare function traceLocalSpan<T>({ parentSpan, ...options }: TraceLocalSpanOptions, fn: () => Promise<T>): Promise<T>;
export type LocalSpanRecorder = {
    createLocalSpan: typeof createLocalSpan;
    getActiveLocalSpan: typeof getActiveLocalSpan;
    getLocalParentSpan: typeof getLocalParentSpan;
    getOpenTelemetrySpan: typeof getOpenTelemetrySpan;
    isLocalRecordingSpan: typeof isLocalRecordingSpan;
    isOpenTelemetryIsolatedSpan: typeof isOpenTelemetryIsolatedSpan;
    isLocalSpanRecordingEnabled: typeof isLocalSpanRecordingEnabled;
    isLocalSpanSinkActive: typeof isLocalSpanSinkActive;
    traceLocalSpan: typeof traceLocalSpan;
    withLocalSpan: typeof withLocalSpan;
};
export declare function registerLocalSpanRecorder({ sinkOnly, }?: {
    sinkOnly?: boolean;
}): void;
