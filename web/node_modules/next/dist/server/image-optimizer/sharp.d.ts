export declare function getSharp(concurrency: number | null | undefined, operationCache: boolean | null | undefined): import("sharp").SharpConstructor;
export declare function optimizeImage({ buffer, contentType, quality, width, height, concurrency, operationCache, maxInputPixels, sequentialRead, timeoutInSeconds, mozjpeg, }: {
    buffer: Buffer;
    contentType: string;
    quality: number;
    width: number;
    height?: number;
    concurrency?: number | null;
    operationCache?: boolean | null | undefined;
    maxInputPixels?: number;
    sequentialRead?: boolean | null;
    timeoutInSeconds: number;
    mozjpeg?: boolean;
}): Promise<Buffer>;
