import { type AppHistoryState, type NavigateAction, ScrollBehavior } from './router-reducer/router-reducer-types';
import type { NavigateOptions, PreparedNavigation } from '../../shared/lib/app-router-context.shared-runtime';
import { type LinkInstance } from './links';
import type { RouterTransitionPrefetchIntent } from '../router-transition-types';
export declare function navigate(href: string, navigateType: NavigateAction['navigateType'], scrollBehavior: ScrollBehavior, linkInstanceRef: LinkInstance | null, transitionTypes: string[] | undefined, prefetchIntent: RouterTransitionPrefetchIntent | null): void;
export declare function push(href: string, options?: NavigateOptions): void;
export declare function replace(href: string, options?: NavigateOptions): void;
export declare function traverse(href: string, historyState: AppHistoryState | undefined): void;
/**
 * Start a navigation without committing it (`router.experimental_prepare()`).
 * This performs the same work as a regular navigation, including the dynamic
 * request, but does not update the router. The data is written into the
 * BFCache.
 *
 * Calling `push` or `replace` on the result performs a regular navigation
 * that reuses anything the prepare phase wrote into the BFCache, regardless
 * of stale time, including data that is still streaming in. If the prepared
 * navigation is never committed, nothing else happens; the data stays in the
 * BFCache, where a back/forward navigation to an overlapping segment may
 * observe it.
 */
export declare function prepare(href: string): PreparedNavigation;
/**
 * Sync the router state to a history entry that was written by something
 * other than a router navigation (a userland pushState/replaceState, or a
 * bfcache restore). Unlike a traversal, this does not represent a transition
 * between routes.
 */
export declare function restore(url: URL, historyState: AppHistoryState | undefined): void;
export declare function refresh(): void;
export declare function hmrRefresh(): void;
