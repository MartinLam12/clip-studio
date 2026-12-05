import { getOrCreateGlobalAsyncLocalStorage } from '../../app-render/async-local-storage';
let spanRecorderForTest;
let localSpanExporter;
export function setLocalSpanExporter(exporter) {
    localSpanExporter = exporter;
}
function getLocalSpanSinkStorage() {
    return getOrCreateGlobalAsyncLocalStorage('local-span-sink');
}
export function runWithLocalSpanSink(sink, fn) {
    return getLocalSpanSinkStorage().run(sink, fn);
}
export function isLocalSpanSinkActive() {
    return getLocalSpanSinkStorage().getStore() !== undefined;
}
export function recordSpan(record) {
    if (!isLocalSpanRecordingEnabled()) {
        return;
    }
    const spanRecord = {
        timestamp: getCurrentTimestamp(),
        ...record
    };
    recordSpans([
        spanRecord
    ]);
}
export function recordSpans(spans) {
    exportSpans(spans, getLocalSpanSinkStorage().getStore());
}
export function captureLocalSpanRecorder() {
    const sink = getLocalSpanSinkStorage().getStore();
    return sink ? (spans)=>exportSpans(spans, sink) : exportSpans;
}
function exportSpans(spans, localSpanSink) {
    if (!process.env.__NEXT_DEV_SERVER || spans.length === 0) {
        return;
    }
    for (const span of spans){
        try {
            localSpanSink == null ? void 0 : localSpanSink(span);
        } catch  {
        // A scoped collector must not interrupt application work or later spans.
        }
        spanRecorderForTest == null ? void 0 : spanRecorderForTest(span);
    }
    if (!localSpanSink && (localSpanExporter == null ? void 0 : localSpanExporter.isEnabled())) {
        try {
            localSpanExporter.export(spans);
        } catch  {
        // Recording diagnostics must not interrupt application work.
        }
    }
}
export function setSpanRecorderForTest(recorder) {
    spanRecorderForTest = recorder;
}
export function isLocalSpanRecordingEnabled() {
    if (!process.env.__NEXT_DEV_SERVER) {
        return false;
    }
    return isLocalSpanSinkActive() || spanRecorderForTest !== undefined || ((localSpanExporter == null ? void 0 : localSpanExporter.isEnabled()) ?? false);
}
export function isRequestInsightsEnabled() {
    if (!process.env.__NEXT_DEV_SERVER) {
        return false;
    }
    const value = process.env.__NEXT_REQUEST_INSIGHTS;
    return isEnabledEnvValue(value);
}
function isEnabledEnvValue(value) {
    return value === '1' || value === 'true' || value === true;
}
function getCurrentTimestamp() {
    return performance.timeOrigin + performance.now();
}

//# sourceMappingURL=span-store.js.map