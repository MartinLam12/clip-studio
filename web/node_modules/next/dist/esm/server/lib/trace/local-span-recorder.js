import { SpanStatusCode, trace } from 'next/dist/compiled/@opentelemetry/api';
import { isLocalSpanRecordingEnabled, isLocalSpanSinkActive, captureLocalSpanRecorder } from './span-store';
import { getOrCreateGlobalAsyncLocalStorage } from '../../app-render/async-local-storage';
export { isLocalSpanRecordingEnabled } from './span-store';
const TRACE_ID_HEX_LENGTH = 32;
const SPAN_ID_HEX_LENGTH = 16;
let lastLocalTraceId = 0;
let lastLocalSpanId = 0;
function getLocalTraceId() {
    return (++lastLocalTraceId).toString(16).padStart(TRACE_ID_HEX_LENGTH, '0');
}
export function createLocalSpanId(excludedId) {
    let spanId;
    do {
        spanId = (++lastLocalSpanId).toString(16).padStart(SPAN_ID_HEX_LENGTH, '0');
    }while (spanId === excludedId);
    return spanId;
}
export function createLocalSpan({ name, attributes, links, startTime, traceId, spanId, parentSpanId, delegateSpan, publicParentSpan, isolateOpenTelemetry }) {
    return new LocalRecordingSpan({
        name,
        attributes,
        links,
        startTime,
        delegateSpan,
        publicParentSpan,
        traceId: traceId ?? getLocalTraceId(),
        spanId: spanId ?? createLocalSpanId(),
        parentSpanId,
        requestIdentity: getCurrentRequestIdentity(),
        isolateOpenTelemetry: isolateOpenTelemetry ?? false
    });
}
export function getActiveLocalSpan() {
    var _getLocalSpanAsyncStorage_getStore;
    return (_getLocalSpanAsyncStorage_getStore = getLocalSpanAsyncStorage().getStore()) == null ? void 0 : _getLocalSpanAsyncStorage_getStore.span;
}
export function getLocalParentSpan(publicContext) {
    var _store_publicContext, _store_publicContext1;
    const store = getLocalSpanAsyncStorage().getStore();
    if (!store) return undefined;
    if (isOpenTelemetryIsolatedSpan(store.span)) return store.span;
    // An SDK span opened inside this local scope is the nearer parent.
    if ((publicContext == null ? void 0 : publicContext.traceId) === ((_store_publicContext = store.publicContext) == null ? void 0 : _store_publicContext.traceId) && (publicContext == null ? void 0 : publicContext.spanId) === ((_store_publicContext1 = store.publicContext) == null ? void 0 : _store_publicContext1.spanId)) {
        return store.span;
    }
    return undefined;
}
export function getOpenTelemetrySpan(span) {
    return span instanceof LocalRecordingSpan ? span.getOpenTelemetrySpan() : span;
}
export function reparentLocalSpans(parent, spans) {
    const importedIds = new Map();
    const key = (traceId, spanId)=>`${traceId}:${spanId}`;
    for (const span of spans){
        if (span.traceId && span.spanId) {
            importedIds.set(key(span.traceId, span.spanId), createLocalSpanId(parent.spanId));
        }
    }
    return spans.map((span)=>{
        var _span_links;
        return {
            ...span,
            traceId: parent.traceId,
            spanId: (span.traceId && span.spanId ? importedIds.get(key(span.traceId, span.spanId)) : undefined) ?? createLocalSpanId(parent.spanId),
            parentSpanId: (span.traceId && span.parentSpanId ? importedIds.get(key(span.traceId, span.parentSpanId)) : undefined) ?? parent.spanId,
            links: (_span_links = span.links) == null ? void 0 : _span_links.map((link)=>{
                const spanId = importedIds.get(key(link.traceId, link.spanId));
                return spanId ? {
                    ...link,
                    traceId: parent.traceId,
                    spanId
                } : link;
            })
        };
    });
}
export function isLocalRecordingSpan(span) {
    return span instanceof LocalRecordingSpan;
}
export function isOpenTelemetryIsolatedSpan(span) {
    return span instanceof LocalRecordingSpan && span.isOpenTelemetryIsolated();
}
export function withLocalSpan(span, fn, publicContext) {
    return getLocalSpanAsyncStorage().run({
        span,
        publicContext
    }, fn);
}
/**
 * Records an async operation without replacing or exporting through the active
 * OpenTelemetry context. Nested Next.js spans remain in the local trace.
 */ export async function traceLocalSpan({ parentSpan, ...options }, fn) {
    const resolvedParentSpan = parentSpan === undefined ? getActiveLocalSpan() : parentSpan;
    const parentSpanContext = resolvedParentSpan == null ? void 0 : resolvedParentSpan.spanContext();
    const span = createLocalSpan({
        ...options,
        traceId: parentSpanContext == null ? void 0 : parentSpanContext.traceId,
        parentSpanId: parentSpanContext == null ? void 0 : parentSpanContext.spanId,
        isolateOpenTelemetry: true
    });
    return withLocalSpan(span, async ()=>{
        try {
            return await fn();
        } catch (err) {
            span.recordException(err);
            span.setStatus({
                code: SpanStatusCode.ERROR
            });
            throw err;
        } finally{
            span.end();
        }
    });
}
// Some development entrypoints, including the proxy adapter, bundle their own
// tracer copy. This versioned function-only registry lets those copies reach
// the externalized recorder without sharing any per-request state globally.
const LOCAL_SPAN_RECORDER_KEY = Symbol.for(`@next/local-span-recorder@${"16.5.0"}`);
function getLocalSpanRecorderApi({ sinkOnly }) {
    return {
        createLocalSpan,
        getActiveLocalSpan,
        getLocalParentSpan,
        getOpenTelemetrySpan,
        isLocalRecordingSpan,
        isOpenTelemetryIsolatedSpan,
        isLocalSpanRecordingEnabled: sinkOnly ? isLocalSpanSinkActive : isLocalSpanRecordingEnabled,
        isLocalSpanSinkActive,
        traceLocalSpan,
        withLocalSpan
    };
}
export function registerLocalSpanRecorder({ sinkOnly = false } = {}) {
    ;
    globalThis[LOCAL_SPAN_RECORDER_KEY] = getLocalSpanRecorderApi({
        sinkOnly
    });
}
function getLocalSpanAsyncStorage() {
    return getOrCreateGlobalAsyncLocalStorage('local-span-storage');
}
class LocalRecordingSpan {
    constructor({ name, attributes, links, startTime, delegateSpan, publicParentSpan, traceId, spanId, parentSpanId, requestIdentity, isolateOpenTelemetry }){
        var _this_openTelemetrySpan;
        this.name = name;
        this.attributes = cleanSpanStoreAttributes(attributes);
        this.events = [];
        this.delegateSpan = delegateSpan;
        this.openTelemetrySpan = delegateSpan ?? publicParentSpan;
        this.openTelemetrySpanContext = (_this_openTelemetrySpan = this.openTelemetrySpan) == null ? void 0 : _this_openTelemetrySpan.spanContext();
        this.openTelemetryIsolated = isolateOpenTelemetry;
        this.spanContextValue = (delegateSpan == null ? void 0 : delegateSpan.spanContext()) ?? {
            traceId,
            spanId,
            traceFlags: 0
        };
        this.links = getSpanStoreLinks(links);
        this.parentSpanId = parentSpanId;
        this.requestIdentity = requestIdentity;
        this.recordSpans = captureLocalSpanRecorder();
        this.startTime = getTimestamp(startTime);
        this.statusCode = undefined;
        this.statusMessage = undefined;
        this.exception = undefined;
        this.ended = false;
    }
    spanContext() {
        return this.spanContextValue;
    }
    isOpenTelemetryIsolated() {
        return this.openTelemetryIsolated;
    }
    getOpenTelemetrySpan() {
        return this.openTelemetrySpan ?? (this.openTelemetrySpanContext ? trace.wrapSpanContext(this.openTelemetrySpanContext) : undefined);
    }
    setAttribute(key, value) {
        var _this_delegateSpan;
        if (this.ended) {
            return this;
        }
        this.attributes[key] = value;
        (_this_delegateSpan = this.delegateSpan) == null ? void 0 : _this_delegateSpan.setAttribute(key, value);
        return this;
    }
    setAttributes(attributes) {
        var _this_delegateSpan;
        if (this.ended) {
            return this;
        }
        // OpenTelemetry attributes may be undefined. Ignore them instead of
        // overwriting an existing value as Object.assign would.
        for (const key of Object.keys(attributes)){
            const value = attributes[key];
            if (value !== undefined) {
                this.attributes[key] = value;
            }
        }
        (_this_delegateSpan = this.delegateSpan) == null ? void 0 : _this_delegateSpan.setAttributes(attributes);
        return this;
    }
    addEvent(name, attributesOrStartTime, startTime) {
        var _this_delegateSpan;
        if (this.ended) {
            return this;
        }
        const eventTime = startTime === undefined && isTimestampInput(attributesOrStartTime) ? attributesOrStartTime : startTime;
        this.events.push({
            name,
            timestamp: getTimestamp(eventTime),
            attributes: isSpanStoreAttributes(attributesOrStartTime) ? cleanSpanStoreAttributes(attributesOrStartTime) : undefined
        });
        (_this_delegateSpan = this.delegateSpan) == null ? void 0 : _this_delegateSpan.addEvent(name, attributesOrStartTime, startTime);
        return this;
    }
    setStatus(status) {
        var _this_delegateSpan;
        if (this.ended) {
            return this;
        }
        this.statusCode = status.code;
        this.statusMessage = status.message;
        (_this_delegateSpan = this.delegateSpan) == null ? void 0 : _this_delegateSpan.setStatus(status);
        return this;
    }
    updateName(name) {
        var _this_delegateSpan;
        if (this.ended) {
            return this;
        }
        this.name = name;
        (_this_delegateSpan = this.delegateSpan) == null ? void 0 : _this_delegateSpan.updateName(name);
        return this;
    }
    end(endTime) {
        if (this.ended) {
            return;
        }
        this.ended = true;
        try {
            var _this_delegateSpan;
            (_this_delegateSpan = this.delegateSpan) == null ? void 0 : _this_delegateSpan.end(endTime);
        } finally{
            try {
                this.record(endTime);
            } finally{
                this.releaseReferences();
            }
        }
    }
    isRecording() {
        return !this.ended;
    }
    recordException(exception, time) {
        var _this_delegateSpan;
        if (this.ended) {
            return;
        }
        this.exception = getSpanStoreException(exception);
        this.events.push({
            name: 'exception',
            timestamp: getTimestamp(time),
            attributes: getSpanStoreExceptionAttributes(this.exception)
        });
        (_this_delegateSpan = this.delegateSpan) == null ? void 0 : _this_delegateSpan.recordException(exception, time);
    }
    record(endTime) {
        const recordAttributes = Object.keys(this.attributes).length > 0 ? this.attributes : undefined;
        this.recordSpans == null ? void 0 : this.recordSpans.call(this, [
            {
                timestamp: getTimestamp(),
                name: this.name,
                startTime: this.startTime,
                durationMs: Math.max(0, getTimestamp(endTime) - this.startTime),
                status: this.statusCode === SpanStatusCode.ERROR ? 'error' : 'ok',
                traceId: this.spanContextValue.traceId,
                spanId: this.spanContextValue.spanId,
                parentSpanId: this.parentSpanId,
                requestId: this.requestIdentity.requestId,
                requestInsightKind: this.requestIdentity.requestInsightKind,
                requestInsightSource: this.requestIdentity.requestInsightSource,
                requestInsightProxyStatus: this.requestIdentity.requestInsightProxyStatus,
                htmlRequestId: this.requestIdentity.htmlRequestId,
                route: getStringAttribute(recordAttributes, 'next.route') ?? getStringAttribute(recordAttributes, 'http.route') ?? this.requestIdentity.route,
                url: getStringAttribute(recordAttributes, 'http.url') ?? this.requestIdentity.url,
                attributes: recordAttributes,
                links: this.links,
                events: this.events.length > 0 ? this.events : undefined,
                error: this.getRecordError()
            }
        ]);
    }
    releaseReferences() {
        // AsyncLocalStorage can keep an ended span reachable when work spawned
        // inside the span outlives it. Keep only the immutable span context and
        // primitive timing/identity fields needed by the Span API after end.
        this.name = '';
        this.attributes = {};
        this.events = [];
        this.delegateSpan = undefined;
        this.openTelemetrySpan = undefined;
        this.links = undefined;
        this.requestIdentity = {};
        this.recordSpans = undefined;
        this.statusMessage = undefined;
        this.exception = undefined;
    }
    getRecordError() {
        if (this.exception) {
            return this.exception;
        }
        if (this.statusCode === SpanStatusCode.ERROR && this.statusMessage) {
            return {
                message: this.statusMessage
            };
        }
        return undefined;
    }
}
function getSpanStoreLinks(links) {
    const spanStoreLinks = links == null ? void 0 : links.map((link)=>({
            traceId: link.context.traceId,
            spanId: link.context.spanId,
            attributes: cleanSpanStoreAttributes(link.attributes)
        }));
    return (spanStoreLinks == null ? void 0 : spanStoreLinks.length) ? spanStoreLinks : undefined;
}
function cleanSpanStoreAttributes(attributes) {
    const cleanedAttributes = {};
    if (attributes) {
        for (const key of Object.keys(attributes)){
            const value = attributes[key];
            if (value !== undefined) {
                cleanedAttributes[key] = value;
            }
        }
    }
    return cleanedAttributes;
}
function getTimestamp(time) {
    if (time instanceof Date) {
        return time.getTime();
    }
    if (Array.isArray(time)) {
        return time[0] * 1000 + time[1] / 1000000;
    }
    if (typeof time === 'number') {
        return time < performance.timeOrigin / 2 ? performance.timeOrigin + time : time;
    }
    return performance.timeOrigin + performance.now();
}
function getStringAttribute(attributes, key) {
    const value = attributes == null ? void 0 : attributes[key];
    return typeof value === 'string' ? value : undefined;
}
function isSpanStoreAttributes(value) {
    return typeof value === 'object' && value !== null && !Array.isArray(value) && !(value instanceof Date);
}
function isTimestampInput(value) {
    return typeof value === 'number' || Array.isArray(value) || value instanceof Date;
}
function getSpanStoreException(exception) {
    if (exception instanceof Error) {
        return {
            type: exception.name,
            message: exception.message
        };
    }
    if (typeof exception === 'string') {
        return {
            message: exception
        };
    }
    if (exception && typeof exception === 'object') {
        var _exception_constructor;
        return {
            type: (_exception_constructor = exception.constructor) == null ? void 0 : _exception_constructor.name,
            message: 'message' in exception ? String(exception.message) : undefined
        };
    }
    return undefined;
}
function getSpanStoreExceptionAttributes(exception) {
    if (!exception) {
        return undefined;
    }
    const attributes = {};
    if (exception.type !== undefined) {
        attributes['exception.type'] = exception.type;
    }
    if (exception.message !== undefined) {
        attributes['exception.message'] = exception.message;
    }
    return Object.keys(attributes).length > 0 ? attributes : undefined;
}
function getCurrentRequestIdentity() {
    try {
        const { getRequestInsightsIdentity } = require('./request-insights-identity');
        const { workAsyncStorage } = require('../../app-render/work-async-storage.external');
        const { workUnitAsyncStorage } = require('../../app-render/work-unit-async-storage.external');
        const workStore = workAsyncStorage.getStore();
        const workUnitStore = workUnitAsyncStorage.getStore();
        const requestInsightsIdentity = getRequestInsightsIdentity();
        const url = workUnitStore && 'url' in workUnitStore ? workUnitStore.url : undefined;
        return {
            requestId: (requestInsightsIdentity == null ? void 0 : requestInsightsIdentity.requestId) ?? (workStore == null ? void 0 : workStore.requestId),
            requestInsightKind: requestInsightsIdentity == null ? void 0 : requestInsightsIdentity.kind,
            requestInsightSource: requestInsightsIdentity == null ? void 0 : requestInsightsIdentity.source,
            requestInsightProxyStatus: requestInsightsIdentity == null ? void 0 : requestInsightsIdentity.proxyStatus,
            htmlRequestId: (requestInsightsIdentity == null ? void 0 : requestInsightsIdentity.htmlRequestId) ?? (workStore == null ? void 0 : workStore.htmlRequestId),
            route: workStore == null ? void 0 : workStore.route,
            url: url ? `${url.pathname}${url.search}` : requestInsightsIdentity == null ? void 0 : requestInsightsIdentity.url
        };
    } catch  {
        return {};
    }
}

//# sourceMappingURL=local-span-recorder.js.map