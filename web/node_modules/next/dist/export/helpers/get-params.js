"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "getParams", {
    enumerable: true,
    get: function() {
        return getParams;
    }
});
const _routematcher = require("../../shared/lib/router/utils/route-matcher");
const _routeregex = require("../../shared/lib/router/utils/route-regex");
function getParams(page, pathname) {
    const params = (0, _routematcher.getRouteMatcher)((0, _routeregex.getRouteRegex)(page))(pathname);
    if (!params) {
        throw new Error(`The provided export path '${pathname}' doesn't match the '${page}' page.\nRead more: https://nextjs.org/docs/messages/export-path-mismatch`);
    }
    return params;
}

//# sourceMappingURL=get-params.js.map