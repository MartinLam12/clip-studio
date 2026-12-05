export const REQUEST_INSIGHT_REQUEST_SPAN_TYPE = 'BaseServer.handleRequest';
export const REQUEST_INSIGHT_PROXY_SPAN_TYPE = 'Middleware.execute';
export const REQUEST_INSIGHT_SOURCES = [
    'page',
    'app-route',
    'pages-api',
    'image',
    'asset',
    'proxy',
    'instant-insights',
    'unknown'
];
const MAX_REQUEST_INSIGHT_DELTA_RECORDS = 128;
export function createRequestInsightDelta(request, spanOffset, fetchOffset) {
    const spans = request.spans.slice(spanOffset, spanOffset + MAX_REQUEST_INSIGHT_DELTA_RECORDS);
    return {
        ...request,
        spanOffset,
        fetchOffset,
        spans,
        fetches: request.fetches.slice(fetchOffset, fetchOffset + MAX_REQUEST_INSIGHT_DELTA_RECORDS - spans.length)
    };
}
export const MAX_LIVE_COMPLETED_REQUEST_INSIGHTS = 500;
export function isSameRequestInsightFetch(first, second) {
    return first.url === second.url && (first.index !== undefined && second.index !== undefined ? first.index === second.index : first.startTime === second.startTime);
}
export function getRequestInsightKind(insight) {
    return insight.kind ?? 'request';
}
export function getRequestInsightSource(insight) {
    if (getRequestInsightKind(insight) === 'instant-insights') {
        return 'instant-insights';
    }
    return insight.source ?? 'unknown';
}
export function getRequestInsightKey(insight) {
    return `${getRequestInsightKind(insight)}:${insight.requestId}`;
}
/**
 * Whether `insight` describes the request with `requestId`: the request itself
 * or an Instant Insights entry for it, which shares its request ID.
 */ export function isRequestInsightFor(insight, requestId) {
    return insight.requestId === requestId;
}

//# sourceMappingURL=request-insights.js.map