"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "getExternalBrowserRuntimeSrc", {
    enumerable: true,
    get: function() {
        return getExternalBrowserRuntimeSrc;
    }
});
const _getassetquerystring = require("./get-asset-query-string");
function getExternalBrowserRuntimeSrc(ctx, buildManifest, externalBrowserRuntime, assetPrefix, crossOrigin, subresourceIntegrityManifest) {
    if (!externalBrowserRuntime) {
        return undefined;
    }
    const file = buildManifest.externalBrowserRuntimeFile;
    if (file === undefined) {
        // Deliberately fatal rather than falling back to inline scripts. Silently
        // reverting would serve a document that needs `unsafe-inline` to an app
        // configured on the assumption that it does not.
        throw new Error('`experimental.externalBrowserRuntime` is enabled but the runtime asset is missing from the build manifest. ' + 'This usually means `.next` was produced by a build that did not have the flag enabled. Rebuild the app.');
    }
    return {
        src: `${assetPrefix}/_next/${file}${(0, _getassetquerystring.getAssetQueryString)(ctx, false)}`,
        integrity: subresourceIntegrityManifest == null ? void 0 : subresourceIntegrityManifest[file],
        crossOrigin
    };
}

//# sourceMappingURL=get-external-browser-runtime-src.js.map