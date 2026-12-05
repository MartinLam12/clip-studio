import type { NextConfigComplete, NextConfigRuntime } from '../config-shared';
import type { setupFsCheck } from './router-utils/filesystem';
import { RouteKind } from '../route-kind';
/**
 * The route table Node sends Switchyard (src/server/switchyard/routing). It
 * tells Switchyard which requests it may send straight to a route.go worker.
 * Switchyard goes direct only when Node would have passed the request to that
 * worker unchanged; everything else still goes to Node.
 *
 * An app gets an empty table (a `reason`) when anything Node runs before
 * matching a route could apply: proxy.ts or proxy.go, `next.config` headers,
 * redirects or rewrites, i18n, or an instrumentation hook, whose tracing
 * direct requests would skip.
 */
export type SwitchyardRouteTable = Readonly<{
    contract: {
        version: 1;
    };
    reason: string;
}> | Readonly<{
    contract: {
        version: 1;
    };
    maxHeaderBytes: number;
    compress: boolean;
    nodePrefixes: readonly string[];
    nodeRequestHeaders: readonly string[];
    nodeExact: readonly string[];
    goExact: Readonly<Record<string, string>>;
    dynamic: ReadonlyArray<{
        path: readonly PatternEntry[];
        go?: string;
    }>;
    /**
     * How Switchyard sends a direct request and its response, for the
     * host's HTTP code. The routing package reads only the fields above.
     */
    direct: Readonly<{
        stripRequestHeaders: readonly string[];
        stripRequestHeaderPrefixes: readonly string[];
    }>;
}>;
/** One segment of a route pattern, as in the router contract spec (9.1). */
export type PatternEntry = string | Readonly<{
    param: string;
}> | Readonly<{
    rest: string;
    min: 0 | 1;
}>;
export type SwitchyardRouteTableInput = Readonly<{
    goRoutes: boolean;
    basePath: string;
    hasI18n: boolean;
    trailingSlash: boolean;
    compress: boolean;
    useFileSystemPublicRoutes: boolean;
    hasMiddleware: boolean;
    hasInstrumentation: boolean;
    /** NEXT_PRIVATE_TEST_HEADERS: Node keeps internal headers then. */
    keepsInternalHeaders: boolean;
    headers: readonly unknown[];
    onMatchHeaders: ReadonlyArray<{
        source: string;
        has?: ReadonlyArray<{
            type: string;
            key?: string;
        }>;
    }>;
    redirects: ReadonlyArray<{
        internal?: boolean;
    }>;
    beforeFilesRewrites: readonly unknown[];
    afterFilesRewrites: readonly unknown[];
    /** Paths without basePath, as the router's file lookup keeps them. */
    publicFiles: Iterable<string>;
    appFiles: Iterable<string>;
    pageFiles: Iterable<string>;
    /** Dynamic routes in the router's order. */
    dynamicRoutes: ReadonlyArray<{
        page: string;
        dataRouteRegex?: string;
    }>;
    /** The app route registered for a pathname, as the router knows it. */
    appRoute: (pathname: string) => {
        kind: RouteKind;
        page: string;
    } | undefined;
    internalHeaders: readonly string[];
    maxHeaderBytes: number;
}>;
export declare function buildSwitchyardRouteTable(input: SwitchyardRouteTableInput): SwitchyardRouteTable;
/**
 * Turns a route's page path into a segment list, or undefined when a segment
 * isn't one of the forms Switchyard can match exactly as Node does. Segments
 * are read with getSegmentParam, the parser the router itself uses.
 */
export declare function patternOf(page: string): PatternEntry[] | undefined;
type FsChecker = Awaited<ReturnType<typeof setupFsCheck>>;
/** What collectSwitchyardRouteTable reads from the router's file lookup. */
export type SwitchyardFsChecker = Pick<FsChecker, 'getMiddlewareMatchers' | 'headers' | 'onMatchHeaders' | 'redirects' | 'rewrites' | 'publicFolderItems' | 'appFiles' | 'pageFiles' | 'getDynamicRoutes' | 'getRouteDefinition'>;
/** What collectSwitchyardRouteTable reads from the app's config. */
export type SwitchyardConfig = Pick<NextConfigComplete | NextConfigRuntime, 'distDir' | 'basePath' | 'i18n' | 'trailingSlash' | 'compress' | 'useFileSystemPublicRoutes'> & {
    experimental: Pick<NextConfigRuntime['experimental'], 'goRoutes'>;
};
/**
 * Builds Switchyard's route table from what the router loaded at
 * startup, so Switchyard and Node route from the same data.
 */
export declare function collectSwitchyardRouteTable(opts: Readonly<{
    dir: string;
    config: SwitchyardConfig;
    fsChecker: SwitchyardFsChecker;
}>): SwitchyardRouteTable;
export {};
