import type { RequestInsightKind, RequestInsightProxyStatus, RequestInsightSource } from '../../../shared/lib/request-insights';
export type RequestInsightsIdentity = Readonly<{
    requestId: string;
    debugRequestId?: string;
    kind?: RequestInsightKind;
    source?: RequestInsightSource;
    proxyStatus?: RequestInsightProxyStatus;
    htmlRequestId: string;
    url: string | undefined;
}>;
export declare function resolveRequestInsightsIdentity({ previousIdentity, requestIdHeader, htmlRequestIdHeader, url, createRequestId, }: {
    previousIdentity: RequestInsightsIdentity | undefined;
    requestIdHeader: string | string[] | undefined;
    htmlRequestIdHeader: string | string[] | undefined;
    url: string | undefined;
    createRequestId: () => string;
}): RequestInsightsIdentity;
export declare function runWithRequestInsightsIdentity<T>(identity: RequestInsightsIdentity, fn: () => T): T;
export declare function getRequestInsightsIdentity(): RequestInsightsIdentity | undefined;
