import { type IncomingMessage, type ServerResponse } from 'http';
/**
 * What NativeRouteManager reports about its workers: a worker is ready to
 * serve a page, or a worker takes no new requests (it exited, or is being
 * retired). Switchyard (switchyard.ts) uses this to send
 * route.go requests to workers itself.
 */
export type NativeRouteWorkerEvent = Readonly<{
    event: 'worker';
    page: string;
    /** The route ID Node sends the worker as x-matched-path. */
    route?: string;
    address: string;
    tokenHeader: string;
    token: string;
}> | Readonly<{
    event: 'gone';
    address: string;
    token: string;
}>;
/**
 * Registers the one observer of every NativeRouteManager's workers, replacing
 * any earlier one. Pass undefined to stop observing.
 */
export declare function observeNativeRouteWorkers(observer: ((event: NativeRouteWorkerEvent) => void) | undefined): void;
/** Owns worker activation and lifetime, never compilation or filesystem watching. */
export declare class NativeRouteManager {
    private readonly distDir;
    private readonly dev;
    private workers;
    private routes;
    private targets;
    private closed;
    private activePages;
    private allWorkers;
    constructor(distDir: string, dev: boolean);
    private readTarget;
    private start;
    private launch;
    private retire;
    private getWorker;
    invoke(page: string, entry: string, req: IncomingMessage, res: ServerResponse, url: string): Promise<void>;
    /**
     * Return a response to Next's middleware adapter without finishing the client
     * response. `originalUrl` is the URL before the adapter's proxy.ts
     * normalization: proxy.go applies its own, stricter normalization.
     */
    invokeMiddleware(entry: string, req: Request, originalUrl?: string, rawHeaders?: string[]): Promise<Response>;
    reconcile(pages: ReadonlySet<string>): void;
    close(): Promise<void>;
}
