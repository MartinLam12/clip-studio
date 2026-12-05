type SetupResult = {
    status: 'pull_request_opened' | 'already_installed' | 'pull_request_open' | 'cancelled' | 'blocked' | 'failed';
};
export declare function projectPathExists({ root, path, platform, }: {
    root: string;
    path: string;
    platform: NodeJS.Platform;
}): boolean;
export declare function setupUpgradeCI({ directory: requestedDirectory, policy, }: {
    directory: string;
    policy: true | string;
}): Promise<SetupResult>;
export {};
