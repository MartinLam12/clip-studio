/**
 * Optimistically removes the types managed by `next dev`
 * (`{distDirRoot}/dev/types`), unless we can tell that a `next dev` session is
 * running.
 *
 * We do this because tsconfig includes both sets of types, and without
 * `next dev` running its types become stale. The types of `next build` and
 * `next dev` merge, so just deleting the dev types works.
 *
 * Must be called after the SWC bindings are loaded.
 */
export declare function removeStaleDevTypes({ distDirRoot, }: {
    /** The absolute configured `distDir`, before `next dev` appends `dev`. */
    distDirRoot: string;
}): Promise<void>;
