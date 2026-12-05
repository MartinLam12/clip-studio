/** The default for `experimental.imgOptTimeoutInSeconds`. */
export declare const DEFAULT_IMG_OPT_TIMEOUT_IN_SECONDS = 7;
/** The content types that nsio can encode. */
export declare const NSIO_OUTPUT_MIME_TYPES: readonly string[];
/**
 * The input formats that nsio allows. These are the same formats that
 * `getSharp()` allows, minus HEIC/HEIF, which is blocked by
 * `imageOptimizerTransform`, and minus SVG, which is never optimized, even
 * with `dangerouslyAllowSVG` (it's passed through instead).
 *
 * nsio throws if it sees an input image that is not allowlisted, which
 * protects against type confusion bugs.
 * e.g. https://github.com/vercel/next.js/security/advisories/GHSA-7qx7-33qx-rqx2
 */
export declare const NSIO_INPUT_FORMATS: readonly ["avif", "gif", "jpeg", "png", "tiff", "webp"];
