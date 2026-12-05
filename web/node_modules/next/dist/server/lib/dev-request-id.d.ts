type HeaderValue = string | string[] | undefined;
export declare function getValidatedDevRequestId(value: HeaderValue): string | undefined;
export declare function getValidatedDevHtmlRequestId(value: HeaderValue): string | undefined;
export declare function filterInvalidDevRequestIdHeaders(headers: Record<string, HeaderValue>): void;
export {};
