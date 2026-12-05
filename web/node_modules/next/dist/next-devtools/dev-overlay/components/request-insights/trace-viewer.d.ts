import type { RequestInsight } from '../../../shared/request-insights';
export type TraceItem = {
    id: string;
    spanId?: string;
    parentSpanId?: string;
    spanType?: string;
    category: 'nextjs' | 'application';
    label: string;
    fullLabel?: string;
    startTime: number;
    durationMs?: number;
    status: 'ok' | 'error' | 'pending';
    kind: 'span' | 'fetch';
    depth: number;
};
export type TraceRange = {
    startTime: number;
    durationMs: number;
};
export declare function getTraceNavigationIndex(currentIndex: number, itemCount: number, key: string): number | undefined;
export declare function getTraceItems(request: RequestInsight, verbose: boolean, currentOrigin?: string): TraceItem[];
export declare function getTraceRange(request: RequestInsight): TraceRange;
export declare function getTracePosition(item: TraceItem, range: TraceRange): {
    left: number;
    width: number;
    offsetMs: number;
};
