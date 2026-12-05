import { type VersionInfo } from './parse-version-info';
export declare const matchNextPageBundleRequest: import("../../shared/lib/router/utils/path-match").PatchMatcher;
/**
 * Version info to send while the registry request from `getVersionInfo()`
 * is still pending. Never await that request before talking to the browser.
 * A slow registry would otherwise delay the dev overlay.
 */
export declare function getPendingVersionInfo(): VersionInfo;
export declare function getVersionInfo(): Promise<VersionInfo>;
