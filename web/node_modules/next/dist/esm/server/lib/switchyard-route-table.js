import fs from 'fs';
import http from 'http';
import path from 'path';
import { INSTRUMENTATION_HOOK_FILENAME } from '../../lib/constants';
import { INTERNAL_HEADERS } from './server-ipc/utils';
import { RouteKind } from '../route-kind';
import { getSegmentParam } from '../../shared/lib/router/utils/get-segment-param';
import { INTERCEPTION_ROUTE_MARKERS } from '../../shared/lib/router/utils/interception-routes';
const VERSION = 1;
export function buildSwitchyardRouteTable(input) {
    const reason = ineligibleReason(input);
    if (reason) return {
        contract: {
            version: VERSION
        },
        reason
    };
    // Headers added when a rule matches (a deploymentId adds two). One that
    // only applies under /_next/ never meets a direct request; one that
    // depends on a request header sends requests with that header to Node.
    const nodeRequestHeaders = new Set();
    for (const rule of input.onMatchHeaders){
        var _rule_has;
        const source = rule.source.startsWith(input.basePath + '/') ? rule.source.slice(input.basePath.length) : rule.source;
        if (source.startsWith('/_next/')) continue;
        const header = (_rule_has = rule.has) == null ? void 0 : _rule_has.find((condition)=>condition.type === 'header');
        if (!(header == null ? void 0 : header.key)) {
            return {
                contract: {
                    version: VERSION
                },
                reason: 'headers'
            };
        }
        nodeRequestHeaders.add(header.key.toLowerCase());
    }
    const nodeExact = new Set([
        ...input.publicFiles,
        ...input.pageFiles
    ]);
    const goExact = {};
    for (const pathname of input.appFiles){
        const route = input.appRoute(pathname);
        if ((route == null ? void 0 : route.kind) === RouteKind.APP_ROUTE_GO) goExact[pathname] = route.page;
        else nodeExact.add(pathname);
    }
    const dynamic = [];
    for (const route of input.dynamicRoutes){
        // Pages data routes only match /_next/data/..., which always goes to Node.
        if (route.dataRouteRegex) continue;
        const pattern = patternOf(route.page);
        // Leaving one route out would change which route matches first, so a
        // pattern Switchyard can't match sends the whole app to Node, static
        // route.go routes included.
        if (!pattern) {
            return {
                contract: {
                    version: VERSION
                },
                reason: `unsupported route pattern ${route.page}`
            };
        }
        const app = input.appRoute(route.page);
        dynamic.push((app == null ? void 0 : app.kind) === RouteKind.APP_ROUTE_GO ? {
            path: pattern,
            go: app.page
        } : {
            path: pattern
        });
    }
    if (Object.keys(goExact).length === 0 && !dynamic.some((route)=>route.go)) {
        return {
            contract: {
                version: VERSION
            },
            reason: 'no route.go routes'
        };
    }
    return {
        contract: {
            version: VERSION
        },
        maxHeaderBytes: input.maxHeaderBytes,
        compress: input.compress,
        // Next.js's own files, and the legacy static/ folder, whose contents the
        // table doesn't list.
        nodePrefixes: [
            '/_next/',
            '/static/'
        ],
        nodeRequestHeaders: [
            ...nodeRequestHeaders
        ],
        nodeExact: [
            ...nodeExact
        ].sort(),
        goExact,
        dynamic,
        direct: {
            stripRequestHeaders: [
                ...input.internalHeaders
            ],
            stripRequestHeaderPrefixes: [
                'x-next-internal-'
            ]
        }
    };
}
function ineligibleReason(input) {
    if (!input.goRoutes) return 'experimental.goRoutes is off';
    if (input.hasMiddleware) return 'proxy';
    if (input.hasInstrumentation) return 'instrumentation';
    if (input.hasI18n) return 'i18n';
    if (input.keepsInternalHeaders) return 'NEXT_PRIVATE_TEST_HEADERS';
    if (!input.useFileSystemPublicRoutes) return 'useFileSystemPublicRoutes';
    if (input.headers.length) return 'headers';
    if (input.beforeFilesRewrites.length || input.afterFilesRewrites.length) {
        return 'rewrites';
    }
    // With trailingSlash: false, Next adds its own redirects that remove a
    // trailing slash; Switchyard sends every path ending in "/" to Node.
    if (input.trailingSlash) return 'trailingSlash';
    if (input.redirects.some((redirect)=>!redirect.internal)) {
        return 'redirects';
    }
    // Not handled yet: Switchyard would have to strip the basePath.
    if (input.basePath) return 'basePath';
    return undefined;
}
/**
 * Turns a route's page path into a segment list, or undefined when a segment
 * isn't one of the forms Switchyard can match exactly as Node does. Segments
 * are read with getSegmentParam, the parser the router itself uses.
 */ export function patternOf(page) {
    if (page === '/') return [];
    const segments = page.split('/').slice(1);
    const pattern = [];
    for (const [i, segment] of segments.entries()){
        // Interception markers ("(..)photo", "(.)[id]") come with rewrites of
        // their own. getSegmentParam strips the marker before reading the
        // parameter, and loses it for "(.)[[...x]]", so check first.
        if (INTERCEPTION_ROUTE_MARKERS.some((marker)=>segment.startsWith(marker))) {
            return undefined;
        }
        const param = getSegmentParam(segment);
        if (!param) {
            // A literal segment. Brackets getSegmentParam didn't read as a
            // parameter ("a[b]") are a form Switchyard doesn't match.
            if (segment === '' || /[[\]]/.test(segment)) return undefined;
            pattern.push(segment);
            continue;
        }
        // getSegmentParam reads "[a][b]" as one parameter named "a][b", and "[]"
        // as a parameter with an empty name; the router reads the first as
        // parameter a followed by the literal "[b]", and the second as the
        // literal "[]".
        if (!param.paramName || /[[\]]/.test(param.paramName)) return undefined;
        if (param.paramType === 'dynamic') {
            pattern.push({
                param: param.paramName
            });
        } else if (param.paramType === 'catchall' || param.paramType === 'optional-catchall') {
            // A catch-all can only end a pattern.
            if (i !== segments.length - 1) return undefined;
            pattern.push({
                rest: param.paramName,
                min: param.paramType === 'catchall' ? 1 : 0
            });
        } else {
            return undefined;
        }
    }
    return pattern;
}
/**
 * Builds Switchyard's route table from what the router loaded at
 * startup, so Switchyard and Node route from the same data.
 */ export function collectSwitchyardRouteTable(opts) {
    var _fsChecker_getMiddlewareMatchers;
    const { config, fsChecker } = opts;
    const serverDir = path.join(opts.dir, config.distDir, 'server');
    return buildSwitchyardRouteTable({
        goRoutes: Boolean(config.experimental.goRoutes),
        basePath: config.basePath,
        hasI18n: Boolean(config.i18n),
        trailingSlash: Boolean(config.trailingSlash),
        compress: config.compress !== false,
        useFileSystemPublicRoutes: config.useFileSystemPublicRoutes !== false,
        // The router's own test for a proxy (proxy.ts, middleware or proxy.go),
        // as in router-server.ts. Without a proxy the matcher is `() => false`,
        // a function with no parameters; a real matcher takes some, so `length`
        // (the function's parameter count) tells the two apart.
        hasMiddleware: Boolean((_fsChecker_getMiddlewareMatchers = fsChecker.getMiddlewareMatchers()) == null ? void 0 : _fsChecker_getMiddlewareMatchers.length),
        hasInstrumentation: fs.existsSync(path.join(serverDir, `${INSTRUMENTATION_HOOK_FILENAME}.js`)),
        keepsInternalHeaders: Boolean(process.env.NEXT_PRIVATE_TEST_HEADERS),
        headers: fsChecker.headers,
        onMatchHeaders: fsChecker.onMatchHeaders,
        redirects: fsChecker.redirects,
        beforeFilesRewrites: fsChecker.rewrites.beforeFiles,
        afterFilesRewrites: fsChecker.rewrites.afterFiles,
        publicFiles: fsChecker.publicFolderItems,
        appFiles: fsChecker.appFiles,
        pageFiles: fsChecker.pageFiles,
        dynamicRoutes: fsChecker.getDynamicRoutes(),
        appRoute: (pathname)=>fsChecker.getRouteDefinition('appFile', pathname, undefined),
        internalHeaders: INTERNAL_HEADERS,
        maxHeaderBytes: http.maxHeaderSize
    });
}

//# sourceMappingURL=switchyard-route-table.js.map