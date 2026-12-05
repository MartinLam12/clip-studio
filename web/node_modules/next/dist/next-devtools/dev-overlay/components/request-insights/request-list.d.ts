import { type RequestInsight, type RequestInsightSpan } from '../../../shared/request-insights';
import { getRequestInsightIsRsc, getRequestInsightStatusCode, hasRequestInsightProxyActivity } from '../../../shared/request-insights-summary';
export { getRequestInsightIsRsc, getRequestInsightStatusCode, hasRequestInsightProxyActivity, };
export declare function getActiveRequestKey(requests: readonly RequestInsight[], selectedRequestKey: string | null): string | null;
export declare function isInternalRequestInsight(request: Pick<RequestInsight, 'kind'>): boolean;
export type RequestListEntry = {
    request: RequestInsight;
    nested: boolean;
};
export declare function getRequestListEntries(requests: readonly RequestInsight[], showInternal: boolean): RequestListEntry[];
export type RequestInsightRowType = 'page' | 'page-load' | 'rsc' | 'api' | 'image' | 'asset' | 'proxy' | 'instant-insights' | 'unknown';
export type RequestInsightRowTypePresentation = Readonly<{
    type: RequestInsightRowType;
    label: string;
    accessibleLabel: string;
}>;
export declare function getRequestInsightRowType(request: RequestInsight, pageLoad?: boolean): RequestInsightRowTypePresentation;
export declare function getCanonicalRequestSpan(request: Pick<RequestInsight, 'route' | 'spans'>): RequestInsightSpan | undefined;
export type RequestInsightRepresentation = 'html' | 'rsc' | 'not-applicable' | 'unknown';
export declare function getRequestInsightRepresentation(request: RequestInsight): RequestInsightRepresentation;
export declare function getRequestInsightSummaryTypeLabel(request: RequestInsight): string;
export declare function isPageLoadRequest(request: RequestInsight, initialRequestId: string | undefined): boolean;
