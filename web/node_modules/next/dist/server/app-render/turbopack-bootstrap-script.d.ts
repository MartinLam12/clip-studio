import { type BuildManifest } from '../get-page-files';
export type TurbopackBootstrap = {
    scriptContent: string;
    data?: never;
} | {
    scriptContent?: never;
    data: string;
};
export declare function getTurbopackBootstrap(buildManifest: BuildManifest, pages: readonly string[], externalBrowserRuntime: boolean): TurbopackBootstrap | undefined;
/**
 * A Cache Components static shell cannot carry a per-request CSP nonce, so its
 * bootstrap is emitted with the resume. Data templates need no nonce and are
 * consumed by the shared Turbopack runtime, before the framework entry can run.
 */
export declare function createTurbopackBootstrapStream(bootstrap: TurbopackBootstrap, nonce: string | undefined): ReadableStream<Uint8Array>;
/**
 * The bootstrap for serving a static shell on its own, without the resume that
 * normally includes it. Returns undefined when the build has no bootstrap params.
 */
export declare function createTurbopackBootstrapStreamForPage(buildManifest: BuildManifest, page: string, nonce: string | undefined, externalBrowserRuntime: boolean): ReadableStream<Uint8Array> | undefined;
