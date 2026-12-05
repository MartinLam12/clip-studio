"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
0 && (module.exports = {
    getRequestInsight: null,
    listRequestInsights: null
});
function _export(target, all) {
    for(var name in all)Object.defineProperty(target, name, {
        enumerable: true,
        get: all[name]
    });
}
_export(exports, {
    getRequestInsight: function() {
        return getRequestInsight;
    },
    listRequestInsights: function() {
        return listRequestInsights;
    }
});
const _path = /*#__PURE__*/ _interop_require_default(require("path"));
const _lockfile = require("../build/lockfile");
const _getprojectdir = require("../lib/get-project-dir");
const _formatduration = require("../shared/lib/format-duration");
const _requestinsights = require("../shared/lib/request-insights");
const _requestinsightssummary = require("../shared/lib/request-insights-summary");
const _config = /*#__PURE__*/ _interop_require_default(require("../server/config"));
const _utils = require("../server/lib/utils");
const _constants = require("../shared/lib/constants");
function _interop_require_default(obj) {
    return obj && obj.__esModule ? obj : {
        default: obj
    };
}
const DEFAULT_FETCH_LIMIT = 5;
const DEV_SERVER_DISCOVERY_TIMEOUT_MS = 1000;
const DEV_SERVER_DISCOVERY_RETRY_MS = 50;
async function listRequestInsights(options, directory, rawJson = false) {
    const snapshot = await loadSnapshot(options, directory);
    if (rawJson && options.json) {
        console.log(JSON.stringify(snapshot, null, 2));
        return;
    }
    const { route } = options;
    const requests = route ? snapshot.requests.filter((request)=>matchesRoute(request, route)) : snapshot.requests;
    const byStart = options.sort === 'start';
    // Both orders keep the most recent requests; `start` lays them out in
    // timeline order so overlapping work reads top to bottom.
    const recentRequests = requests.slice(-options.limit);
    const visibleRequests = byStart ? recentRequests.sort((first, second)=>first.startTime - second.startTime) : recentRequests.reverse();
    if (options.json) {
        console.log(JSON.stringify({
            requests: visibleRequests.map(summarizeListRequest)
        }, null, 2));
        return;
    }
    if (requests.length === 0) {
        console.log(route ? `No retained requests match "${route}".` : 'No request insights captured yet.');
        return;
    }
    console.log(`Showing ${visibleRequests.length} of ${requests.length} ${route ? 'matching' : 'retained'} requests (${byStart ? 'most recent, by start time' : 'newest first'}).`);
    const firstStart = Math.min(...snapshot.requests.map((request)=>request.startTime));
    const displayIds = getUniqueDisplayIds(snapshot.requests);
    for (const request of visibleRequests){
        printRequestSummary(request, displayIds.get(request) ?? request.requestId, byStart ? firstStart : undefined);
    }
}
async function getRequestInsight(requestId, options, directory) {
    const snapshot = await loadSnapshot(options, directory);
    const request = findRequest(snapshot.requests, requestId, options.kind);
    if (options.json) {
        console.log(JSON.stringify({
            request
        }, null, 2));
    } else {
        printRequestDetails(request, snapshot.requests);
    }
}
async function loadSnapshot(options, directory) {
    const devServerUrl = options.url ? parseDevServerUrl(options.url) : await discoverDevServerUrl(directory);
    const endpoint = new URL(_constants.REQUEST_INSIGHTS_DEV_ENDPOINT, devServerUrl);
    const response = await fetch(endpoint).catch((error)=>(0, _utils.printAndExit)(`Failed to reach ${endpoint.toString()}: ${error instanceof Error ? error.message : String(error)}`));
    const text = await response.text();
    let data;
    try {
        data = JSON.parse(text);
    } catch  {
        (0, _utils.printAndExit)(`Invalid response from ${endpoint.toString()}: ${text}`);
    }
    if (!response.ok) {
        (0, _utils.printAndExit)(getResponseError(data, response.status));
    }
    if (!isRequestInsightsSnapshot(data)) {
        return (0, _utils.printAndExit)(`Invalid response from ${endpoint.toString()}: expected requests and fetches to be arrays.`);
    }
    return data;
}
function summarizeListRequest(request) {
    const summary = (0, _requestinsightssummary.summarizeRequestInsight)(request);
    // Keep list JSON small; get --json returns the full request.
    return {
        requestId: summary.requestId,
        kind: (0, _requestinsights.getRequestInsightKind)(summary),
        source: summary.source,
        route: summary.route,
        url: summary.url,
        startTime: summary.startTime,
        durationMs: summary.durationMs,
        status: summary.status,
        statusCode: summary.statusCode,
        isRsc: summary.isRsc,
        spanCount: summary.spanCount,
        fetchCount: summary.fetchCount,
        cacheStatuses: summary.cacheStatuses,
        hasError: summary.hasError
    };
}
function printRequestSummary(request, displayId, timelineOrigin) {
    const route = getDisplayRoute(request);
    const kind = (0, _requestinsights.getRequestInsightKind)(request);
    console.log(`${kind === 'instant-insights' ? `Instant Insights · ${route}` : route} ${(0, _formatduration.formatDuration)(request.durationMs)} ${request.status}`);
    console.log(`  kind ${kind} id ${displayId} page ${shortId(request.htmlRequestId)}`);
    if (timelineOrigin !== undefined) {
        const start = request.startTime - timelineOrigin;
        const end = request.durationMs === undefined ? 'pending' : `+${(0, _formatduration.formatDuration)(start + request.durationMs)}`;
        console.log(`  timeline +${(0, _formatduration.formatDuration)(start)} to ${end}`);
    }
    const visibleFetches = request.fetches.slice(0, DEFAULT_FETCH_LIMIT);
    if (visibleFetches.length < request.fetches.length) {
        console.log(`  showing first ${visibleFetches.length} of ${request.fetches.length} fetches`);
    }
    for (const fetch1 of visibleFetches){
        console.log(`  fetch ${formatFetch(fetch1)}`);
    }
}
function printRequestDetails(request, retainedRequests) {
    console.log(`${getDisplayRoute(request)} ${(0, _formatduration.formatDuration)(request.durationMs)} ${request.status}`);
    console.log(`  request ${request.requestId}`);
    console.log(`  page ${request.htmlRequestId}`);
    const overlaps = getOverlappingRequests(request, retainedRequests);
    if (overlaps.length > 0) {
        console.log('  Overlapping requests:');
        for (const overlap of overlaps){
            console.log(`    ${(0, _formatduration.formatDuration)(overlap.durationMs)} ${(0, _requestinsights.getRequestInsightKind)(overlap.request)} ${overlap.request.requestId} ${overlap.request.route ?? overlap.request.url ?? '-'}`);
        }
    }
    if (request.spans.length === 0) {
        console.log('  No spans recorded.');
    } else {
        console.log('  Spans (relative to request start):');
        for (const span of [
            ...request.spans
        ].sort((first, second)=>first.startTime - second.startTime)){
            console.log(`    +${formatOffset(request, span.startTime)} ${(0, _formatduration.formatDuration)(span.durationMs)} ${span.name}`);
            console.log(`      span ${span.spanId ?? '-'} parent ${span.parentSpanId ?? '-'}`);
        }
    }
    if (request.fetches.length > 0) {
        console.log('  Fetches (relative to request start):');
        for (const fetch1 of request.fetches){
            console.log(`    +${formatOffset(request, fetch1.startTime)} ${formatFetch(fetch1)}`);
        }
    }
    const shellWait = request.spans.find((span)=>{
        var _span_attributes;
        return ((_span_attributes = span.attributes) == null ? void 0 : _span_attributes['next.span_type']) === 'AppRender.waitShellReady' || span.name === 'AppRender.waitShellReady';
    });
    if (typeof (shellWait == null ? void 0 : shellWait.durationMs) === 'number' && shellWait.durationMs >= 100 && shellWait.durationMs >= (request.durationMs ?? 0) / 2) {
        console.log('  Shell readiness dominates this request. Component-level timing is not currently captured.');
    }
}
function formatFetch(fetch1) {
    const cacheReason = fetch1.cacheReason ? ` (${fetch1.cacheReason})` : '';
    return `${(0, _formatduration.formatDuration)(fetch1.durationMs)} ${fetch1.statusCode ?? '-'} ${fetch1.cacheStatus ?? 'unknown'}${cacheReason} ${fetch1.method ?? 'GET'} ${fetch1.url ?? ''}`;
}
function formatOffset(request, startTime) {
    return startTime === undefined ? '-' : (0, _formatduration.formatDuration)(Math.max(0, startTime - request.startTime));
}
function getDisplayRoute(request) {
    return request.route ?? request.url ?? request.requestId;
}
function matchesRoute(request, route) {
    if (request.route === route) return true;
    if (!request.url) return false;
    try {
        return new URL(request.url, 'http://next.local').pathname === route;
    } catch  {
        return false;
    }
}
function findRequest(requests, id, kind) {
    const candidates = kind ? requests.filter((request)=>(0, _requestinsights.getRequestInsightKind)(request) === kind) : requests;
    const requestId = resolveRequestId(candidates.map((request)=>request.requestId), id);
    const related = candidates.filter((request)=>(0, _requestinsights.isRequestInsightFor)(request, requestId));
    // `get` shows one entry; the request wins over its Instant Insights entry
    // unless --kind asks for the latter.
    return related.find((request)=>(0, _requestinsights.getRequestInsightKind)(request) === 'request') ?? related[0];
}
function resolveRequestId(requestIds, id) {
    if (requestIds.includes(id)) return id;
    const matches = new Set(requestIds.filter((requestId)=>requestId.startsWith(id)));
    if (matches.size === 0) {
        return (0, _utils.printAndExit)(`No retained request matches "${id}".`);
    }
    if (matches.size > 1) {
        return (0, _utils.printAndExit)(`Request ID prefix "${id}" is ambiguous (${matches.size} matches).`);
    }
    return [
        ...matches
    ][0];
}
async function discoverDevServerUrl(directory) {
    const projectDir = (0, _getprojectdir.getProjectDir)(directory);
    const config = await (0, _config.default)(_constants.PHASE_DEVELOPMENT_SERVER, projectDir);
    const lockfilePath = _path.default.join(projectDir, config.distDir, 'lock');
    const deadline = Date.now() + DEV_SERVER_DISCOVERY_TIMEOUT_MS;
    while(Date.now() < deadline){
        const serverUrl = readDevServerUrl(lockfilePath);
        if (serverUrl) return serverUrl;
        await new Promise((resolve)=>setTimeout(resolve, DEV_SERVER_DISCOVERY_RETRY_MS));
    }
    return (0, _utils.printAndExit)(`Unable to discover a running Next.js dev server from ${lockfilePath}. Start next dev or pass --url.`);
}
function readDevServerUrl(lockfilePath) {
    const lockfileContent = (0, _lockfile.readLockfileContent)(lockfilePath);
    const serverInfo = lockfileContent ? (0, _lockfile.parseDevServerInfo)(lockfileContent) : undefined;
    // A crashed server can leave a readable file after the OS releases its lock.
    return serverInfo && typeof serverInfo.appUrl === 'string' && isProcessAlive(serverInfo.pid) ? parseDevServerUrl(serverInfo.appUrl) : undefined;
}
function isProcessAlive(pid) {
    if (typeof pid !== 'number') return true;
    try {
        process.kill(pid, 0);
        return true;
    } catch (error) {
        return error.code === 'EPERM';
    }
}
function getResponseError(data, status) {
    if (typeof data === 'object' && data !== null && 'error' in data && typeof data.error === 'string') {
        return data.error;
    }
    return `Request failed with ${status}`;
}
function isRequestInsightsSnapshot(data) {
    return typeof data === 'object' && data !== null && 'requests' in data && Array.isArray(data.requests) && data.requests.every(isRequestInsight);
}
function isRequestInsight(request) {
    return typeof request === 'object' && request !== null && 'fetches' in request && Array.isArray(request.fetches);
}
function parseDevServerUrl(value) {
    let url;
    try {
        url = new URL(value);
    } catch  {
        return (0, _utils.printAndExit)(`Invalid dev server URL "${value}". Pass a valid HTTP or HTTPS URL.`);
    }
    if (url.protocol !== 'http:' && url.protocol !== 'https:') {
        return (0, _utils.printAndExit)(`Invalid dev server URL "${value}". Pass a valid HTTP or HTTPS URL.`);
    }
    return url;
}
function shortId(id) {
    if (!id) {
        return '-';
    }
    return id.length > 8 ? id.slice(0, 8) : id;
}
function getUniqueDisplayIds(requests) {
    const result = new Map();
    for (const request of requests){
        let length = Math.min(8, request.requestId.length);
        while(length < request.requestId.length && !isUniqueRequestPrefix(requests, request, length)){
            length++;
        }
        result.set(request, request.requestId.slice(0, length));
    }
    return result;
}
function isUniqueRequestPrefix(requests, request, length) {
    const prefix = request.requestId.slice(0, length);
    return !requests.some((candidate)=>candidate !== request && candidate.requestId.startsWith(prefix));
}
function getOverlappingRequests(request, requests) {
    const now = Date.now();
    const requestEnd = request.status === 'pending' ? now : request.startTime + (request.durationMs ?? 0);
    return requests.filter((candidate)=>candidate.requestId !== request.requestId).map((candidate)=>{
        const candidateEnd = candidate.status === 'pending' ? now : candidate.startTime + (candidate.durationMs ?? 0);
        return {
            request: candidate,
            durationMs: Math.min(requestEnd, candidateEnd) - Math.max(request.startTime, candidate.startTime)
        };
    }).filter((overlap)=>overlap.durationMs > 0).sort((first, second)=>second.durationMs - first.durationMs);
}

//# sourceMappingURL=next-request-insights.js.map