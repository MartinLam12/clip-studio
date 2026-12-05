import { getRequestInsightKey, getRequestInsightKind, getRequestInsightSource, REQUEST_INSIGHT_PROXY_SPAN_TYPE, REQUEST_INSIGHT_REQUEST_SPAN_TYPE } from './request-insights';
export const REQUEST_INSIGHT_FILTERS = [
    'source:page',
    'source:api',
    'source:image',
    'source:asset',
    'source:unknown',
    'representation:html',
    'representation:rsc',
    'representation:unknown',
    'activity:proxy',
    'activity:instant-insights',
    'status:error',
    'status:http-4xx',
    'status:http-5xx',
    'fetches:present',
    'fetches:none',
    'cache:hit',
    'cache:miss',
    'cache:skip',
    'cache:none'
];
export function summarizeRequestInsight(request) {
    return {
        requestId: request.requestId,
        kind: request.kind,
        source: request.source,
        proxyStatus: request.proxyStatus,
        htmlRequestId: request.htmlRequestId,
        route: request.route,
        url: request.url,
        startTime: request.startTime,
        durationMs: request.durationMs,
        completedAt: request.completedAt,
        status: request.status,
        spanCount: request.spans.length,
        fetchCount: request.fetches.length,
        statusCode: getRequestInsightStatusCode(request),
        isRsc: getRequestInsightIsRsc(request),
        hasError: hasRequestInsightError(request),
        hasProxyActivity: hasRequestInsightProxyActivity(request),
        cacheStatuses: [
            ...new Set(getRequestInsightCacheStatuses(request).filter((status)=>status === 'hit' || status === 'miss' || status === 'skip'))
        ]
    };
}
export function getRequestInsightStatusCode(request) {
    return getCanonicalThenAnySpanAttribute(request, 'http.status_code', (value)=>typeof value === 'number');
}
export function getRequestInsightIsRsc(request) {
    // Missing or non-boolean next.rsc means the representation is unknown.
    return getCanonicalThenAnySpanAttribute(request, 'next.rsc', (value)=>typeof value === 'boolean');
}
/** Keys of the newest RSC and HTML page requests, exempt from window eviction. */ export function getLatestPageRequestInsightKeys(completedRequests) {
    let rsc;
    let html;
    for(let i = completedRequests.length - 1; i >= 0 && !(rsc && html); i--){
        const request = completedRequests[i];
        if (request.source !== 'page') continue;
        const isRsc = getRequestInsightIsRsc(request);
        if (isRsc === true) rsc ??= getRequestInsightKey(request);
        else if (isRsc === false) html ??= getRequestInsightKey(request);
    }
    const keys = new Set();
    if (rsc) keys.add(rsc);
    if (html) keys.add(html);
    return keys;
}
export function hasRequestInsightError(request) {
    return request.status === 'error' || request.spans.some((span)=>span.status === 'error' || span.error);
}
export function hasRequestInsightProxyActivity(request) {
    return getRequestInsightSource(request) === 'proxy' || request.proxyStatus === 'matched' || request.spans.some((span)=>span.attributes?.['next.span_type'] === REQUEST_INSIGHT_PROXY_SPAN_TYPE);
}
function getRequestInsightCacheStatuses(request) {
    return request.fetches.flatMap((fetch)=>fetch.cacheStatus ? [
            fetch.cacheStatus
        ] : []);
}
export function getRequestInsightTags(request) {
    const tags = new Set();
    const source = getRequestInsightSource(request);
    switch(source){
        case 'page':
            tags.add('source:page');
            break;
        case 'app-route':
        case 'pages-api':
            tags.add('source:api');
            break;
        case 'image':
            tags.add('source:image');
            break;
        case 'asset':
            tags.add('source:asset');
            break;
        case 'unknown':
            tags.add('source:unknown');
            break;
        case 'proxy':
        case 'instant-insights':
            break;
    }
    if (source === 'page') {
        const isRsc = getRequestInsightIsRsc(request);
        tags.add(isRsc === true ? 'representation:rsc' : isRsc === false ? 'representation:html' : 'representation:unknown');
    } else if (source === 'unknown') {
        tags.add('representation:unknown');
    }
    if (hasRequestInsightProxyActivity(request)) {
        tags.add('activity:proxy');
    }
    if (getRequestInsightKind(request) === 'instant-insights') {
        tags.add('activity:instant-insights');
    }
    if (hasRequestInsightError(request)) {
        tags.add('status:error');
    }
    const statusCode = getRequestInsightStatusCode(request);
    if (statusCode !== undefined && statusCode >= 400 && statusCode < 500) {
        tags.add('status:http-4xx');
    } else if (statusCode !== undefined && statusCode >= 500 && statusCode < 600) {
        tags.add('status:http-5xx');
    }
    if (request.fetches.length === 0) {
        tags.add('fetches:none');
        tags.add('cache:none');
    } else {
        tags.add('fetches:present');
        for (const cacheStatus of getRequestInsightCacheStatuses(request)){
            if (cacheStatus === 'hit' || cacheStatus === 'miss' || cacheStatus === 'skip') {
                tags.add(`cache:${cacheStatus}`);
            }
        }
    }
    return tags;
}
export function matchesRequestInsightFilters(request, filters) {
    const tags = getRequestInsightTags(request);
    const filtersByFacet = new Map();
    for (const filter of filters){
        const facet = filter.slice(0, filter.indexOf(':'));
        const facetFilters = filtersByFacet.get(facet);
        if (facetFilters) {
            facetFilters.push(filter);
        } else {
            filtersByFacet.set(facet, [
                filter
            ]);
        }
    }
    for (const facetFilters of filtersByFacet.values()){
        if (!facetFilters.some((filter)=>tags.has(filter))) {
            return false;
        }
    }
    return true;
}
function getCanonicalThenAnySpanAttribute(request, key, isValue) {
    let latestRequestSpan;
    let latestMatchedRouteSpan;
    for (const span of request.spans){
        if (span.attributes?.['next.span_type'] !== REQUEST_INSIGHT_REQUEST_SPAN_TYPE) {
            continue;
        }
        if (!latestRequestSpan || span.startTime >= latestRequestSpan.startTime) {
            latestRequestSpan = span;
        }
        if (request.route && span.attributes?.['next.route'] === request.route && (!latestMatchedRouteSpan || span.startTime >= latestMatchedRouteSpan.startTime)) {
            latestMatchedRouteSpan = span;
        }
    }
    const canonicalValue = (latestMatchedRouteSpan ?? latestRequestSpan)?.attributes?.[key];
    if (isValue(canonicalValue)) {
        return canonicalValue;
    }
    for (const span of request.spans){
        const value = span.attributes?.[key];
        if (isValue(value)) {
            return value;
        }
    }
}

//# sourceMappingURL=request-insights-summary.js.map