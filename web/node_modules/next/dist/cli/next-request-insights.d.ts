import { type RequestInsightKind } from '../shared/lib/request-insights';
type DevServerOptions = {
    url?: string;
};
export type ListRequestInsightsOptions = DevServerOptions & {
    json?: boolean;
    route?: string;
    sort: 'newest' | 'start';
    limit: number;
};
export type GetRequestInsightOptions = DevServerOptions & {
    json?: boolean;
    kind?: RequestInsightKind;
};
export declare function listRequestInsights(options: ListRequestInsightsOptions, directory?: string, rawJson?: boolean): Promise<void>;
export declare function getRequestInsight(requestId: string, options: GetRequestInsightOptions, directory?: string): Promise<void>;
export {};
