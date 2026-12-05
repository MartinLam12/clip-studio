import type { webpack } from 'next/dist/compiled/webpack/webpack';
type OutputFileSystem = NonNullable<webpack.Compiler['outputFileSystem']>;
/**
 * Whether the dev server reads this emitted file outside of webpack, e.g.
 * through `loadManifest` / `evalManifest`. `build-manifest.json`,
 * `next-font-manifest.json`, `page_client-reference-manifest.js` and so on.
 */
export declare function isManifestFile(filePath: string): boolean;
/**
 * Returns a webpack output file system that writes manifest files atomically.
 *
 * Webpack writes emitted assets in place, truncating the file first. In dev,
 * a request that renders an already-built route (it doesn't wait for an
 * in-flight rebuild) can read a manifest while it is being rewritten. It then
 * sees an empty or partial file and fails with `Manifest file is empty` or
 * `Unexpected end of JSON input`. Writing manifests with `writeFileAtomic`
 * (temp file + rename, the same helper Turbopack's manifests use) means a
 * reader sees either the old or the new manifest.
 *
 * Manifests are written straight to disk with Node's `fs`, bypassing the given
 * file system's `writeFile`. That is intended for Next.js's disk-backed dev output: the
 * dev server reads these manifests from disk with Node's `fs` anyway, and
 * Next.js doesn't set a custom output file system.
 *
 * The returned object inherits every other method from `fs`, which is left
 * untouched. Webpack shares one file system object (graceful-fs) between all
 * compilers, so it must not be patched in place.
 */
export declare function createAtomicManifestOutputFileSystem(fs: OutputFileSystem): OutputFileSystem;
export {};
