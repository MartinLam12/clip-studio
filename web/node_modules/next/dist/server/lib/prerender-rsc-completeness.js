"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "getRscPrerenderCompleteness", {
    enumerable: true,
    get: function() {
        return getRscPrerenderCompleteness;
    }
});
const _renderingmode = require("../../build/rendering-mode");
function getRscPrerenderCompleteness(route) {
    if (route === undefined || route.response === undefined) {
        return undefined;
    }
    if (route.renderingMode === _renderingmode.RenderingMode.PARTIALLY_STATIC) {
        // PPR entries set prefetchDataRoute only for complete static RSC payloads.
        return route.prefetchDataRoute ? 'complete' : 'empty';
    }
    return route.response === 'complete' ? 'complete' : 'empty';
}

//# sourceMappingURL=prerender-rsc-completeness.js.map