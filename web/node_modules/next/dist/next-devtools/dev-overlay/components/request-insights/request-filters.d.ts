import { type RequestInsight } from '../../../shared/request-insights';
import { type RequestInsightFilter } from '../../../shared/request-insights-summary';
export type { RequestInsightFilter } from '../../../shared/request-insights-summary';
export type RequestInsightFilterGroup = Readonly<{
    label: string;
    options: ReadonlyArray<{
        value: RequestInsightFilter;
        label: string;
    }>;
}>;
export declare const REQUEST_INSIGHT_FILTER_GROUPS: readonly RequestInsightFilterGroup[];
type RequestInsightFilterResult = Readonly<{
    requests: RequestInsight[];
    matchingRequestCount: number;
    totalRequestCount: number;
    optionCounts: Readonly<Record<RequestInsightFilter, number>>;
}>;
export declare function getRequestInsightFilterResult(requests: readonly RequestInsight[], activeFilters: readonly RequestInsightFilter[], showInternal?: boolean): RequestInsightFilterResult;
export declare function toggleRequestInsightFilter(activeFilters: readonly RequestInsightFilter[], filter: RequestInsightFilter): RequestInsightFilter[];
