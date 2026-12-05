type CacheLifeConfig = {
    expire?: number;
};
/**
 * This function allows you to purge [cached data](https://nextjs.org/docs/app/building-your-application/caching) on-demand for a specific cache tag.
 *
 * The second argument specifies a [`cacheLife`](https://nextjs.org/docs/app/api-reference/functions/cacheLife#reference) profile
 * (e.g. `"max"`), or a `{ expire }` object. For immediate expiration in Server Actions, use
 * [`updateTag`](https://nextjs.org/docs/app/api-reference/functions/updateTag) instead.
 *
 * In a Server Action, `expire: 0` also triggers
 * [`updateTag`'s client refresh and invalidation](https://nextjs.org/docs/app/api-reference/functions/updateTag#client-cache-behavior).
 * A nonzero `expire`, such as `"max"`, does not trigger these client effects.
 *
 * Read more: [Next.js Docs: `revalidateTag`](https://nextjs.org/docs/app/api-reference/functions/revalidateTag)
 */
export declare function revalidateTag(tag: string, profile: string | CacheLifeConfig): undefined;
/**
 * This function allows you to update [cached data](https://nextjs.org/docs/app/building-your-application/caching) on-demand for a specific cache tag.
 * This can only be called from within a Server Action to enable read-your-own-writes semantics.
 *
 * Also re-renders the current route and invalidates client cache entries.
 * See [client cache behavior](https://nextjs.org/docs/app/api-reference/functions/updateTag#client-cache-behavior) for the scope.
 *
 * Read more: [Next.js Docs: `updateTag`](https://nextjs.org/docs/app/api-reference/functions/updateTag)
 */
export declare function updateTag(tag: string): undefined;
/**
 * Refreshes the current route from a Server Action.
 *
 * This clears client cache entries used for back/forward navigation, but
 * keeps other prefetched routes and server-side cached data. Use `updateTag`
 * or `revalidatePath` when the mutation changes cached data.
 *
 * Read more: [Next.js Docs: `refresh`](https://nextjs.org/docs/app/api-reference/functions/refresh)
 */
export declare function refresh(): void;
/**
 * This function allows you to purge [cached data](https://nextjs.org/docs/app/building-your-application/caching) on-demand for a specific path.
 *
 * Read more: [Next.js Docs: `revalidatePath`](https://nextjs.org/docs/app/api-reference/functions/revalidatePath)
 */
export declare function revalidatePath(originalPath: string, type?: 'layout' | 'page'): undefined;
export {};
