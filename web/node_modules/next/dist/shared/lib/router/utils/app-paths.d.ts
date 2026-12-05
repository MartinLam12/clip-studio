/**
 * Normalizes an app route so it represents the actual request path. Essentially
 * performing the following transformations:
 *
 * - `/(dashboard)/user/[id]/page` to `/user/[id]`
 * - `/(dashboard)/account/page` to `/account`
 * - `/user/[id]/page` to `/user/[id]`
 * - `/account/page` to `/account`
 * - `/page` to `/`
 * - `/(dashboard)/user/[id]/route` to `/user/[id]`
 * - `/(dashboard)/account/route` to `/account`
 * - `/user/[id]/route` to `/user/[id]`
 * - `/account/route` to `/account`
 * - `/route` to `/`
 * - `/` to `/`
 *
 * @param route the app route to normalize
 * @returns the normalized pathname
 */
export declare function normalizeAppPath(route: string): string;
/**
 * Comparator for sorting app paths so that parallel slot paths (containing
 * `/@`) come before the children/root page path. This keeps the direct
 * children/root page last so it can be selected as the canonical entry.
 *
 * Without this, route group prefixes like `(group)` (char code 0x28) sort
 * before `@` (0x40), causing the children page to sort first instead of last
 * and leading to a manifest mismatch / 404 in webpack dev mode.
 */
export declare function compareAppPaths(a: string, b: string): number;
/**
 * Builds a lookup that selects the app path owning the compiled entry for a
 * normalized route. Catch-all normalization can add app paths from other
 * routes, so only direct paths are candidates. Among those, compareAppPaths
 * deterministically prefers the children/root page, or a stable slot when the
 * route only has slots.
 *
 * Reuse the returned lookup when resolving many pathnames against the same app
 * paths: each app path is normalized once up front instead of once per lookup,
 * which turns resolving every route from O(routes * appPaths) into
 * O(routes + appPaths).
 */
export declare function createAppPageEntryLookup(appPaths: readonly string[], normalizePathname?: (appPath: string) => string): (pathname: string) => string;
/**
 * Selects the app path that owns the compiled entry for a single normalized
 * route. See `createAppPageEntryLookup`, which should be used instead when
 * resolving many pathnames against the same app paths.
 */
export declare function selectAppPageEntry(pathname: string, appPaths: readonly string[], normalizePathname?: (appPath: string) => string): string;
/**
 * Strips the `.rsc` extension if it's in the pathname.
 * Since this function is used on full urls it checks `?` for searchParams handling.
 */
export declare function normalizeRscURL(url: string): string;
