import { getMaxAge } from './get-max-age';
import { ImageError } from './image-error';
import { getSharp } from './sharp';
export { ImageError };
export { getMaxAge };
export { getSharp };
export interface ImageUpstream {
    buffer: Buffer;
    contentType: string | null | undefined;
    cacheControl: string | null | undefined;
    etag: string;
}
export interface ImageOptimizerTransformParams {
    href: string;
    width: number;
    quality: number;
    mimeType: string;
}
export interface ImageOptimizerTransformLogger {
    error(...args: unknown[]): void;
    warnOnce(message: string): void;
}
export interface ImageOptimizerTransformOptions {
    /** Allows SVG sources. Defaults to `false`. */
    dangerouslyAllowSVG?: boolean;
    /** The minimum `maxAge` of the result, in seconds. Defaults to `0`. */
    minimumCacheTTL?: number;
    /**
     * With sharp, the number of libvips threads used for each image. With
     * `safeImageOptimization`, the maximum number of images optimized in
     * parallel.
     */
    concurrency?: number | null;
    /** Enables or disables the libvips operation cache. */
    operationCache?: boolean | null;
    /** The maximum number of pixels in a source image. */
    maxInputPixels?: number;
    /** Passed to sharp as `sequentialRead`. */
    sequentialRead?: boolean | null;
    /** Per-image processing timeout. Defaults to `7`. */
    timeoutInSeconds?: number;
    /** Encodes JPEG output with mozjpeg. Defaults to `true`. */
    mozjpeg?: boolean;
    /**
     * Optimizes with `@next/safe-image-optimization` (nsio) instead of sharp.
     * Defaults to `false`.
     */
    safeImageOptimization?: boolean;
    logger?: ImageOptimizerTransformLogger;
}
export interface ImageOptimizerResult {
    buffer: Buffer;
    contentType: string;
    maxAge: number;
    etag: string;
    upstreamEtag: string;
    /**
     * `true` when `buffer` was transformed. `false` when the upstream image was
     * passed through (animated, a bypassed type, or optimization failed).
     */
    optimized: boolean;
    error?: unknown;
}
export declare function imageOptimizerTransform(imageUpstream: ImageUpstream, paramsResult: ImageOptimizerTransformParams, opts?: ImageOptimizerTransformOptions): Promise<ImageOptimizerResult>;
