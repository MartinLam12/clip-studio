import type { CacheIndicatorState } from '../../cache-indicator';
export declare enum Status {
    None = "none",
    Rendering = "rendering",
    RenderingColdCache = "rendering-cold-cache",
    RenderingCacheDisabled = "rendering-cache-disabled",
    Compiling = "compiling"
}
export declare function getCurrentStatus(buildingIndicator: boolean, renderingIndicator: boolean, cacheIndicator: CacheIndicatorState): Status;
interface StatusIndicatorProps {
    status: Status;
}
/**
 * Temporary status text shown in the badge next to the N while compiling or
 * rendering. It is plain text, not a button, and goes away on its own. Cold
 * and cache-disabled renders read as plain "Rendering"; the persistent cache
 * badge explains the cache state once the load settles.
 */
export declare function StatusIndicator({ status }: StatusIndicatorProps): import("react").JSX.Element | null;
export {};
