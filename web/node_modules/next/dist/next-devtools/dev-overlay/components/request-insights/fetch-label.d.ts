export type FetchOriginKind = 'same-origin' | 'external' | 'unknown';
export type FetchUrlPresentation = {
    fullUrl: string;
    path: string;
    originKind: FetchOriginKind;
    originLabel: string;
};
export declare function getFetchUrlPresentation(url: string | undefined, currentOrigin: string | undefined, pathLength?: number, originLength?: number): FetchUrlPresentation;
export declare function truncateMiddle(value: string, maxLength: number): string;
