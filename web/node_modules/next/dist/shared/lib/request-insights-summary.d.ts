import { type RequestInsight } from './request-insights';
export type RequestInsightFilter = 'source:page' | 'source:api' | 'source:image' | 'source:asset' | 'source:unknown' | 'representation:html' | 'representation:rsc' | 'representation:unknown' | 'activity:proxy' | 'activity:instant-insights' | 'status:error' | 'status:http-4xx' | 'status:http-5xx' | 'fetches:present' | 'fetches:none' | 'cache:hit' | 'cache:miss' | 'cache:skip' | 'cache:none';
export declare const REQUEST_INSIGHT_FILTERS: readonly RequestInsightFilter[];
export type RequestInsightSummary = Omit<RequestInsight, 'spans' | 'fetches'> & {
    spanCount: number;
    fetchCount: number;
    statusCode?: number;
    isRsc?: boolean;
    hasError: boolean;
    hasProxyActivity: boolean;
    cacheStatuses: Array<'hit' | 'miss' | 'skip'>;
};
export declare function summarizeRequestInsight(request: RequestInsight): RequestInsightSummary;
export declare function getRequestInsightStatusCode(request: RequestInsight): number | undefined;
export declare function getRequestInsightIsRsc(request: RequestInsight): boolean | undefined;
/** Keys of the newest RSC and HTML page requests, exempt from window eviction. */
export declare function getLatestPageRequestInsightKeys(completedRequests: readonly RequestInsight[]): Set<string>;
export declare function hasRequestInsightError(request: RequestInsight): boolean;
export declare function hasRequestInsightProxyActivity(request: RequestInsight): boolean;
export declare function getRequestInsightTags(request: RequestInsight): Set<RequestInsightFilter>;
export declare function matchesRequestInsightFilters(request: RequestInsight, filters: readonly RequestInsightFilter[]): boolean;
