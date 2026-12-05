import type { FlightRouterState, NavigationFlightResponse } from '../../../shared/lib/app-router-types';
import { type NEXT_ROUTER_PREFETCH_HEADER, type NEXT_ROUTER_PREFETCH_STATIC, type NEXT_ROUTER_PREFETCH_RUNTIME_PREFETCH, type NEXT_ROUTER_PREFETCH_RUNTIME_SHELL, type NEXT_ROUTER_PREFETCH_RUNTIME_NAVIGATION, type NEXT_ROUTER_SEGMENT_PREFETCH_HEADER, NEXT_ROUTER_STATE_TREE_HEADER, NEXT_URL, RSC_HEADER, NEXT_HMR_REFRESH_HEADER, NEXT_HTML_REQUEST_ID_HEADER, NEXT_REQUEST_ID_HEADER } from '../app-router-headers';
import type { PartialTransportData } from '../../../shared/lib/rsc-transport';
import type { NormalizedSearch } from '../segment-cache/cache-key';
export interface FetchServerResponseOptions {
    readonly flightRouterState: FlightRouterState;
    readonly nextUrl: string | null;
    readonly isHmrRefresh?: boolean;
    readonly signal?: AbortSignal;
}
type SpaFetchServerResponseResult = {
    transportData: PartialTransportData | null;
    canonicalUrl: URL;
    renderedSearch: NormalizedSearch;
    couldBeIntercepted: boolean;
    supportsPerSegmentPrefetching: boolean;
    postponed: boolean;
    dynamicStaleTime: number;
    /**
     * Whether the response body was marked partial (contains unresolved
     * dynamic holes), read from the leading isPartial byte. Always false when
     * Cache Components is disabled.
     */
    isResponsePartial: boolean;
    /**
     * The decoded response. It can carry a prefetch response, written into the
     * segment cache by `bufferAndWriteNavigationResponse`.
     */
    flightResponse: NavigationFlightResponse;
    /**
     * The response's bytes, when they were kept, so a shell can be cut from
     * them. Null otherwise.
     */
    responseChunks: Array<Uint8Array> | null;
    debugInfo: Array<any> | null;
    /**
     * Dev only: resolves once the server has flushed the shell-stage content to
     * the stream (or earlier, on a cache miss). The navigation defers revealing
     * the response (resolving its deferred RSCs) until this settles, so React
     * doesn't render a boundary's children before their row has been decoded and
     * commit a premature Suspense fallback. `null` outside the streaming dev
     * render.
     */
    revealAfter: Promise<void> | null;
};
type MpaFetchServerResponseResult = string;
export type FetchServerResponseResult = MpaFetchServerResponseResult | SpaFetchServerResponseResult;
export type RequestHeaders = {
    [RSC_HEADER]?: '1';
    [NEXT_ROUTER_STATE_TREE_HEADER]?: string;
    [NEXT_URL]?: string;
    [NEXT_ROUTER_PREFETCH_HEADER]?: typeof NEXT_ROUTER_PREFETCH_STATIC | typeof NEXT_ROUTER_PREFETCH_RUNTIME_PREFETCH | typeof NEXT_ROUTER_PREFETCH_RUNTIME_SHELL | typeof NEXT_ROUTER_PREFETCH_RUNTIME_NAVIGATION;
    [NEXT_ROUTER_SEGMENT_PREFETCH_HEADER]?: string;
    'x-deployment-id'?: string;
    [NEXT_HMR_REFRESH_HEADER]?: '1';
    'Next-Test-Fetch-Priority'?: RequestInit['priority'];
    [NEXT_HTML_REQUEST_ID_HEADER]?: string;
    [NEXT_REQUEST_ID_HEADER]?: string;
};
/**
 * Fetch the flight data for the provided url. Takes in the current router state
 * to decide what to render server-side.
 */
export declare function fetchServerResponse(url: URL, options: FetchServerResponseOptions): Promise<FetchServerResponseResult>;
export type RSCResponse = {
    ok: boolean;
    redirected: boolean;
    headers: Headers;
    body: ReadableStream<Uint8Array> | null;
    status: number;
    url: string;
    isPartial: boolean;
};
/**
 * Decodes the first `byteLength` bytes of a response, given the response's
 * bytes as `chunks`. Returns null if the decode fails or its root doesn't
 * resolve before the next task. The caller can still use the full response.
 */
export declare function decodeResponsePrefix<T>(chunks: Array<Uint8Array>, byteLength: number, headers: RequestHeaders | undefined): Promise<T | null>;
/**
 * Decodes Flight bytes that are already buffered, either a whole response or
 * a prefix of one. We pass all the bytes to Flight as a single chunk so every
 * row is processed synchronously. That way, a value that resolves late in the
 * response (like vary params) can be read without awaiting, and a prefix
 * reads it as still pending.
 */
export declare function decodeBufferedResponse<T>(buffer: Uint8Array, headers: RequestHeaders | undefined): Promise<T>;
/**
 * Strips the leading isPartial byte from an RSC response stream.
 *
 * The server prepends a single byte: '~' (0x7e) for partial, '#' (0x23) for
 * complete. These bytes cannot appear as the first byte of a valid RSC Flight
 * response (Flight rows start with a hex digit or ':').
 *
 * If the first byte is not a recognized marker, the stream is returned intact
 * and `isPartial` is determined by the cachedNavigations experimental flag.
 */
export declare function stripIsPartialByte(stream: ReadableStream<Uint8Array>): Promise<{
    stream: ReadableStream<Uint8Array>;
    isPartial: boolean;
}>;
export declare function createFetch(url: URL, headers: RequestHeaders, fetchPriority: 'auto' | 'high' | 'low' | null, signal?: AbortSignal): Promise<RSCResponse>;
export declare function createFromNextReadableStream<T>(flightStream: ReadableStream<Uint8Array>, requestHeaders: RequestHeaders | undefined, options?: {
    allowPartialStream?: boolean;
}): Promise<T>;
export {};
