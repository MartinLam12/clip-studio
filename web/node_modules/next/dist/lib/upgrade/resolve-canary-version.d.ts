import type { PackageManager } from '../helpers/get-pkg-manager';
export declare function resolveCanaryVersion(context: {
    directory: string;
    packageManager: PackageManager;
}): Promise<string>;
