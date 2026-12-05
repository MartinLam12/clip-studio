/**
 * The `@next/safe-image-optimization` equivalent of `optimizeImage()`.
 * Supported options are slightly different.
 *
 * Note: Unlike sharp, nsio has no operation cache, so every request decodes and
 * encodes again. This is likely fine, as Next.js has a disk cache that's
 * checked before calling either sharp or nsio.
 */
export declare function nsioOptimizeImage({ buffer, contentType, quality, width, concurrency, maxInputPixels, timeoutInSeconds, mozjpeg, logger, }: {
    buffer: Buffer;
    contentType: string;
    quality: number;
    width: number;
    concurrency?: number | null;
    maxInputPixels?: number;
    timeoutInSeconds: number;
    mozjpeg?: boolean;
    logger?: {
        warnOnce(message: string): void;
    };
}): Promise<Buffer>;
