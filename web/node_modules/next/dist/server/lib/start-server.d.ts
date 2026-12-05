import './cpu-profile';
import '../next';
import '../require-hook';
import type { SelfSignedCertificate } from '../../lib/mkcert';
import { initialize } from './router-server';
export interface StartServerOptions {
    dir: string;
    port: number;
    isDev: boolean;
    hostname?: string;
    allowRetry?: boolean;
    customServer?: boolean;
    minimalMode?: boolean;
    keepAliveTimeout?: number;
    selfSignedCertificate?: SelfSignedCertificate;
    serverFastRefresh?: boolean;
    /**
     * Set when another process owns the public port and forwards to this
     * server (see `switchyard.ts`). Runs once this server listens, before the
     * URLs print, and returns the public address.
     */
    beforeStartLog?: (privateServer: PrivateServer) => Promise<PublicServer>;
    /**
     * Bind again if the OS picks this port for a `port: 0` listener, so a
     * Switchyard can take it.
     */
    avoidPort?: number;
    /** Authenticates client connection metadata from Switchyard. */
    switchyardToken?: string;
}
/** This server's port and HTTP limits, passed to the public listener. */
export type PrivateServer = {
    port: number;
    keepAliveTimeout: number;
    headersTimeout: number;
    requestTimeout: number;
    maxHeaderSize: number;
};
/** The address clients use, when it isn't the one this server listens on. */
export type PublicServer = {
    hostname: string | undefined;
    port: number;
    /** Stops accepting connections and resolves once in-flight requests end. */
    close: () => Promise<void>;
    /**
     * Gives Switchyard the route table, once the router has loaded the
     * app. Until then Switchyard sends every request to this Node server.
     */
    setRouteTable?: (table: import('./switchyard-route-table').SwitchyardRouteTable) => void;
};
export declare function getRequestHandlers({ dir, port, isDev, onDevServerCleanup, server, hostname, minimalMode, keepAliveTimeout, experimentalHttpsServer, serverFastRefresh, quiet, }: {
    dir: string;
    port: number;
    isDev: boolean;
    onDevServerCleanup: ((listener: () => Promise<void>) => void) | undefined;
    server?: import('http').Server;
    hostname?: string;
    minimalMode?: boolean;
    keepAliveTimeout?: number;
    experimentalHttpsServer?: boolean;
    serverFastRefresh?: boolean;
    quiet?: boolean;
}): ReturnType<typeof initialize>;
export type StartServerResult = {
    distDir: string;
};
export declare function startServer(serverOptions: StartServerOptions): Promise<StartServerResult>;
