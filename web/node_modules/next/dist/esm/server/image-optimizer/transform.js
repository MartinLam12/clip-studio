// WARNING: This module is publicly exposed as
// `next/experimental/image-optimizer-transform` and consumed outside this repo,
// so its location and export surface are a stable contract. Please keep this
// module lightweight with very few imports since it runs in a child process.
// Please do NOT add new imports without considering their impact on its
// dependency graph.
import isAnimated from 'next/dist/compiled/is-animated';
import { detectContentType } from './detect-content-type';
import { AVIF, BMP, GIF, HEIC, ICNS, ICO, JPEG, JXL, PNG, SVG, WEBP } from './image-type';
import { getImageEtag } from './extract-etag';
import { getMaxAge } from './get-max-age';
import { ImageError } from './image-error';
import { getSharp, optimizeImage } from './sharp';
import { nsioOptimizeImage } from './nsio';
import { DEFAULT_IMG_OPT_TIMEOUT_IN_SECONDS } from '../../shared/lib/image-optimizer-constants';
export { ImageError };
export { getMaxAge };
export { getSharp };
const ANIMATABLE_TYPES = [
    WEBP,
    PNG,
    GIF
];
const BYPASS_TYPES = [
    SVG,
    ICO,
    ICNS,
    BMP,
    JXL,
    HEIC
];
export async function imageOptimizerTransform(imageUpstream, paramsResult, opts = {}) {
    const { href, quality, width, mimeType } = paramsResult;
    const { buffer: upstreamBuffer, etag: upstreamEtag } = imageUpstream;
    const { dangerouslyAllowSVG = false, minimumCacheTTL = 0 } = opts;
    // `??` instead of a destructuring default, so that `null` is also replaced
    const timeoutInSeconds = opts.timeoutInSeconds ?? DEFAULT_IMG_OPT_TIMEOUT_IN_SECONDS;
    const maxAge = Math.max(minimumCacheTTL, getMaxAge(imageUpstream.cacheControl));
    const upstreamType = await detectContentType(upstreamBuffer);
    if (!upstreamType || !upstreamType.startsWith('image/') || upstreamType.includes(',')) {
        var _opts_logger;
        (_opts_logger = opts.logger) == null ? void 0 : _opts_logger.error("The requested resource isn't a valid image for", href, 'received', upstreamType);
        throw new ImageError(400, "The requested resource isn't a valid image.");
    }
    if (upstreamType.startsWith('image/svg') && !dangerouslyAllowSVG) {
        var _opts_logger1;
        (_opts_logger1 = opts.logger) == null ? void 0 : _opts_logger1.error(`The requested resource "${href}" has type "${upstreamType}" but dangerouslyAllowSVG is disabled. Consider adding the "unoptimized" property to the <Image>.`);
        throw new ImageError(400, '"url" parameter is valid but image type is not allowed');
    }
    if (ANIMATABLE_TYPES.includes(upstreamType) && isAnimated(upstreamBuffer)) {
        var _opts_logger2;
        (_opts_logger2 = opts.logger) == null ? void 0 : _opts_logger2.warnOnce(`The requested resource "${href}" is an animated image so it will not be optimized. Consider adding the "unoptimized" property to the <Image>.`);
        return {
            buffer: upstreamBuffer,
            contentType: upstreamType,
            maxAge,
            etag: upstreamEtag,
            upstreamEtag,
            optimized: false
        };
    }
    if (BYPASS_TYPES.includes(upstreamType)) {
        return {
            buffer: upstreamBuffer,
            contentType: upstreamType,
            maxAge,
            etag: upstreamEtag,
            upstreamEtag,
            optimized: false
        };
    }
    let contentType;
    if (mimeType) {
        contentType = mimeType;
    } else if (upstreamType === WEBP || upstreamType === AVIF) {
        // Downlevel WebP and AVIF when the client does not advertise support.
        contentType = JPEG;
    } else {
        contentType = upstreamType;
    }
    try {
        const optimizeOpts = {
            ...opts,
            buffer: upstreamBuffer,
            contentType,
            quality,
            width,
            timeoutInSeconds
        };
        const optimizedBuffer = opts.safeImageOptimization ? await nsioOptimizeImage(optimizeOpts) : await optimizeImage(optimizeOpts);
        return {
            buffer: optimizedBuffer,
            contentType,
            maxAge,
            etag: getImageEtag(optimizedBuffer),
            upstreamEtag,
            optimized: true
        };
    } catch (error) {
        // If we fail to optimize, fallback to the original image
        return {
            buffer: upstreamBuffer,
            contentType: upstreamType,
            maxAge: minimumCacheTTL,
            etag: upstreamEtag,
            upstreamEtag,
            optimized: false,
            error
        };
    }
}

//# sourceMappingURL=transform.js.map