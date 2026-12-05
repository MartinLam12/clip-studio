"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "importRequestInsightSpans", {
    enumerable: true,
    get: function() {
        return importRequestInsightSpans;
    }
});
const _spanstore = require("./span-store");
const _localspanrecorder = require("./local-span-recorder");
const _requestinsights = require("./request-insights");
function importRequestInsightSpans(identity, parent, batch) {
    (0, _spanstore.recordSpans)((0, _localspanrecorder.reparentLocalSpans)(parent, batch.spans.filter(_requestinsights.shouldRecordRequestInsightSpan)).map((span)=>({
            ...span,
            requestId: identity.requestId,
            requestInsightKind: identity.kind,
            requestInsightSource: identity.source,
            requestInsightProxyStatus: identity.proxyStatus,
            htmlRequestId: identity.htmlRequestId,
            url: identity.url
        })));
}

//# sourceMappingURL=import-request-insight-spans.js.map