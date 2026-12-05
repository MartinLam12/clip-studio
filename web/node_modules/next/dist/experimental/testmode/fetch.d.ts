import { type TestRequestReader } from './context';
type Fetch = typeof fetch;
export declare const reader: TestRequestReader<Request>;
/**
 * Returns the response supplied by the test proxy, or `null` when there is no
 * test context or the proxy asks to continue the request. A `null` result means
 * the caller must send the request using its original transport, preserving
 * that transport's response handling (such as raw compressed HTTP bodies).
 * Throws if the proxy aborts the request or leaves it unhandled.
 */
export declare function handleProxyFetch(originalFetch: Fetch, request: Request): Promise<Response | null>;
export declare function interceptFetch(originalFetch: Fetch): () => void;
export {};
