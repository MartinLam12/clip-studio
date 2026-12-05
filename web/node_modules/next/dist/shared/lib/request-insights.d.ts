export type RequestInsightKind = 'request' | 'instant-insights';
export declare const REQUEST_INSIGHT_REQUEST_SPAN_TYPE = "BaseServer.handleRequest";
export declare const REQUEST_INSIGHT_PROXY_SPAN_TYPE = "Middleware.execute";
export declare const REQUEST_INSIGHT_SOURCES: readonly ["page", "app-route", "pages-api", "image", "asset", "proxy", "instant-insights", "unknown"];
export type RequestInsightSource = (typeof REQUEST_INSIGHT_SOURCES)[number];
export type RequestInsightProxyStatus = 'matched' | 'bypassed';
export type RequestInsightIdentity = Readonly<{
    requestId: string;
    kind?: RequestInsightKind;
    source?: RequestInsightSource;
    proxyStatus?: RequestInsightProxyStatus;
}>;
type RequestInsightAttributeValue = string | number | boolean | Array<null | undefined | string> | Array<null | undefined | number> | Array<null | undefined | boolean>;
export type RequestInsightSpan = {
    name: string;
    startTime: number;
    durationMs?: number;
    status?: 'ok' | 'error';
    traceId?: string;
    spanId?: string;
    parentSpanId?: string;
    attributes?: Record<string, RequestInsightAttributeValue>;
    links?: Array<{
        traceId: string;
        spanId: string;
        attributes?: Record<string, RequestInsightAttributeValue>;
    }>;
    events?: Array<{
        name: string;
        timestamp: number;
        attributes?: Record<string, RequestInsightAttributeValue>;
    }>;
    error?: {
        type?: string;
        message?: string;
    };
};
export type RequestInsightFetch = {
    url?: string;
    method?: string;
    statusCode?: number;
    startTime?: number;
    durationMs?: number;
    cacheStatus?: string;
    cacheReason?: string;
    index?: number;
};
export type RequestInsight = {
    requestId: string;
    kind?: RequestInsightKind;
    source: RequestInsightSource;
    proxyStatus?: RequestInsightProxyStatus;
    htmlRequestId: string;
    route?: string;
    url?: string;
    startTime: number;
    durationMs?: number;
    completedAt?: number;
    status: 'ok' | 'error' | 'pending';
    spans: RequestInsightSpan[];
    fetches: RequestInsightFetch[];
};
export type RequestInsightsSnapshot = {
    requests: RequestInsight[];
};
export type RequestInsightDelta = RequestInsight & {
    spanOffset: number;
    fetchOffset: number;
};
export declare function createRequestInsightDelta(request: RequestInsight, spanOffset: number, fetchOffset: number): RequestInsightDelta;
export declare const MAX_LIVE_COMPLETED_REQUEST_INSIGHTS = 500;
export declare function isSameRequestInsightFetch(first: RequestInsightFetch, second: RequestInsightFetch): boolean;
export declare function getRequestInsightKind(insight: Pick<RequestInsightIdentity, 'kind'>): RequestInsightKind;
export declare function getRequestInsightSource(insight: Pick<RequestInsightIdentity, 'kind' | 'source'>): RequestInsightSource;
export declare function getRequestInsightKey(insight: RequestInsightIdentity): string;
/**
 * Whether `insight` describes the request with `requestId`: the request itself
 * or an Instant Insights entry for it, which shares its request ID.
 */
export declare function isRequestInsightFor(insight: Pick<RequestInsightIdentity, 'requestId'>, requestId: string): boolean;
export {};
