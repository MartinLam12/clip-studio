import type { NextConfig } from '../../server/config-shared';
export declare function readGoRouteConfig(descriptorPath: string, sourcePath: string): Promise<{
    maxDuration?: number | undefined;
}>;
export declare function readGoProxyConfig(descriptorPath: string, sourcePath: string, nextConfig: Pick<NextConfig, 'basePath' | 'i18n'>): Promise<{
    matchers: ({
        regexp: string;
        originalSource: string;
        has?: ({
            type: "header" | "query" | "cookie";
            key: string;
            value?: string | undefined;
        } | {
            type: "host";
            value: string;
        })[] | undefined;
        locale?: false | undefined;
        missing?: ({
            type: "header" | "query" | "cookie";
            key: string;
            value?: string | undefined;
        } | {
            type: "host";
            value: string;
        })[] | undefined;
    } | {
        regexp: string;
        originalSource: string;
        locale: false | undefined;
        has: {
            type: "header";
            key: string;
            value: string;
        }[];
    })[];
}>;
