import type { RequestInsight } from '../../../shared/request-insights';
type RequestIdentity = Pick<RequestInsight, 'requestId' | 'route' | 'url'>;
export type RequestRouteParam = {
    name: string;
    value: string | string[];
};
export declare function getRequestDisplayUrl(request: RequestIdentity): string;
export declare function getRequestInsightAgentPrompt(request: Pick<RequestInsight, 'requestId'>): string;
export declare function getRequestInsightSpanAgentPrompt(requestId: string, span: {
    spanId: string;
    label: string;
}): string;
export declare function getRequestListDisplayUrl(request: RequestIdentity, rscRequest: boolean): string;
export declare function getRequestRouteParams(request: Pick<RequestIdentity, 'route' | 'url'>, basePath?: string): RequestRouteParam[] | undefined;
export declare function formatRequestRouteParams(params: RequestRouteParam[]): string;
export {};
