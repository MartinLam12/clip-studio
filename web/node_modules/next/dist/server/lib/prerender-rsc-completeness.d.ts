import type { PrerenderManifestRoute } from '../../build';
/**
 * Determine build-time completeness for full-route RSC responses.
 */
export declare function getRscPrerenderCompleteness(route: Pick<PrerenderManifestRoute, 'renderingMode' | 'prefetchDataRoute' | 'response'> | undefined): 'complete' | 'empty' | undefined;
