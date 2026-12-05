import type { DeepReadonly } from '../../shared/lib/deep-readonly';
import type { BuildManifest } from '../get-page-files';
import type { AppRenderContext } from './app-render';
/**
 * Resolves the `unstable_externalRuntimeSrc` value for React's Fizz options.
 *
 * When set, React streams its instruction set as `<template data-rci="" …>`
 * elements instead of inline `<script>` tags, and emits a single
 * `<script src async>` for this runtime itself. It also stops injecting its
 * inline form-replaying runtime, since the external runtime covers it.
 *
 * Returns `undefined` when the feature is off, which leaves React on its default
 * inline-script format. Only pass the result to `renderToReadableStream` and
 * `prerender`: `resume` deliberately does not accept it, because the streaming
 * format is carried in the postponed state's resumable state and the prerendered
 * shell already contains the `<script src>`.
 */
export declare function getExternalBrowserRuntimeSrc(ctx: AppRenderContext, buildManifest: DeepReadonly<BuildManifest>, externalBrowserRuntime: boolean, assetPrefix: string, crossOrigin: undefined | '' | 'anonymous' | 'use-credentials', subresourceIntegrityManifest: DeepReadonly<Record<string, string>> | undefined): {
    src: string;
    integrity: string | undefined;
    crossOrigin: string | undefined;
} | undefined;
