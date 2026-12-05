import type { IncomingMessage } from 'http';
export declare function distinctHeaders(message: Pick<IncomingMessage, 'rawHeaders'>): Record<string, string[]>;
export declare function prepareNativeRequestHeaders(req: Pick<IncomingMessage, 'headers' | 'rawHeaders'>, omitHeader?: string): {
    headers: import("http").IncomingHttpHeaders;
    hasBody: boolean;
};
