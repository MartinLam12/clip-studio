import type { PackageManager } from '../helpers/get-pkg-manager';
type ManagerContext = {
    directory: string;
    packageManager: PackageManager;
};
export declare function readReleaseAgePolicy(context: ManagerContext): Promise<{
    packageManagerVersion: string;
    publishedBefore: number;
    isExcluded: (version: string) => boolean;
} | null>;
export declare function queryReleaseMetadata(context: ManagerContext & {
    packageManagerVersion: string;
}): Promise<string>;
export {};
