/**
 * Where `next start --experimental-new-server` gets the Switchyard executable.
 * The launcher only needs a path to a program that speaks the CLI contract in
 * src/server/switchyard/main.go; how that program is produced can change by
 * adding a source here.
 *
 *   override  __NEXT_EXPERIMENTAL_SWITCHYARD_BINARY=<path>
 *             (tests, CI, local builds)
 *   bundled   dist/server/switchyard/switchyard-<os>-<arch>, built only when
 *             `next` is built with NEXT_BUILD_SWITCHYARD=1
 */
export type SwitchyardBinary = {
    source: 'override';
    path: string;
} | {
    source: 'bundled';
    path: string;
};
export declare function findSwitchyardBinary(input: Readonly<{
    env: NodeJS.ProcessEnv;
    platform: NodeJS.Platform;
    arch: string;
    exists: (path: string) => boolean;
}>): SwitchyardBinary | {
    error: string;
};
