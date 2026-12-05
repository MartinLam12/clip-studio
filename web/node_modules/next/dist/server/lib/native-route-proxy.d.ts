import { type Agent, type IncomingMessage, type ServerResponse } from 'http';
/**
 * The header that names the route a production Go executable serves, as
 * Vercel's routing sets it for the Next.js server in minimal mode.
 */
export declare const NATIVE_ROUTE_HEADER = "x-matched-path";
/**
 * The x-matched-path value that selects a route ID: its UTF-8 bytes, not
 * percent-encoded, as the platform sends it and as the executable reads it. A
 * Node header value is written as one byte per character, so each byte is
 * given as one character.
 */
export declare function nativeRouteHeaderValue(route: string): string;
/** Forwards an admitted request to an authenticated worker's HTTP listener. */
export declare function proxyNativeRequest(req: IncomingMessage, res: ServerResponse, url: string, target: {
    port: number;
    agent: Agent;
    token: string;
}, route: string): Promise<void>;
