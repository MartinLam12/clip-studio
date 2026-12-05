export type GoSdkOptions = {
    /** The Next.js project directory. */
    dir: string;
    /**
     * Turbopack's root (`turbopack.root`, `outputFileTracingRoot`, or `dir`). In a
     * monorepo this is the workspace root: the Go module can live there or in the
     * project, and the SDK can be installed anywhere below it.
     */
    rootDir: string;
    /** The build output directory, which never contains Go sources. */
    distDir?: string;
    /** The SDK directory. Defaults to `go` in the installed `next` package. */
    sdkDir?: string;
};
/**
 * `next dev` and `next build`: map `next/go` to the installed SDK in every Go
 * module that holds the project's Go sources and uses the SDK, like TypeScript
 * setup reconfigures tsconfig.json.
 *
 * - Modules that neither require nor import the SDK are left untouched, because
 *   Go ignores a replacement for a module that is not required.
 * - The requirement is added only when the SDK is imported. It is never
 *   removed; `go mod tidy` does that.
 * - The directory replacement is kept current while the SDK is required. With
 *   pnpm its path changes when Next.js is upgraded.
 * - Packages that import the SDK outside any module get a warning, since Go
 *   cannot resolve it there.
 *
 * Never throws: failures are logged, and Go reports any remaining problem when
 * the handler is compiled.
 */
export declare function ensureGoSdk(options: GoSdkOptions): Promise<void>;
/**
 * Like `ensureGoSdk`, but serialized, so the dev server can call it whenever Go
 * sources change without concurrent `go mod edit` runs.
 */
export declare function ensureGoSdkQueued(options: GoSdkOptions): Promise<void>;
/** The SDK options for a Next.js project, as `next dev` and `next build` use them. */
export declare function goSdkOptions(dir: string, distDir: string, nextConfig: {
    turbopack?: {
        root?: string;
    };
    outputFileTracingRoot?: string;
}): GoSdkOptions;
