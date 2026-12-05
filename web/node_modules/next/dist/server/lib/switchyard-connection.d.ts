import type { IncomingMessage } from 'http';
export declare const SWITCHYARD_CONNECTION_HEADER = "x-nextjs-switchyard-connection";
export declare const SWITCHYARD_HEADER_OVERHEAD = 256;
/** Restore the TCP peer before routing or upgrading a proxied request. */
export declare function restoreSwitchyardConnection(req: IncomingMessage, token: Buffer): boolean;
