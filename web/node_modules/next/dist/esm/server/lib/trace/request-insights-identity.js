import { getOrCreateGlobalAsyncLocalStorage } from '../../app-render/async-local-storage';
import { getValidatedDevHtmlRequestId, getValidatedDevRequestId } from '../dev-request-id';
export function resolveRequestInsightsIdentity({ previousIdentity, requestIdHeader, htmlRequestIdHeader, url, createRequestId }) {
    if (previousIdentity) {
        return previousIdentity;
    }
    const requestId = createRequestId();
    const identity = {
        requestId,
        debugRequestId: getValidatedDevRequestId(requestIdHeader),
        htmlRequestId: getValidatedDevHtmlRequestId(htmlRequestIdHeader) ?? requestId,
        url
    };
    if (process.env.__NEXT_DEV_SERVER) {
        const { startRequestInsight } = require('./request-insights');
        startRequestInsight(identity);
        return identity;
    } else {
        return identity;
    }
}
// This storage covers the part of BaseServer request handling that runs before
// App Render creates workAsyncStorage. Once available, workStore remains the
// primary identity source for locally recorded spans.
function getRequestInsightsIdentityStorage() {
    return getOrCreateGlobalAsyncLocalStorage('request-insights-identity-storage');
}
export function runWithRequestInsightsIdentity(identity, fn) {
    return getRequestInsightsIdentityStorage().run(identity, fn);
}
export function getRequestInsightsIdentity() {
    return getRequestInsightsIdentityStorage().getStore();
}

//# sourceMappingURL=request-insights-identity.js.map