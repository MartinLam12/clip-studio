import { type StartServerOptions, type StartServerResult } from './start-server';
/**
 * `next start` with __NEXT_EXPERIMENTAL_SWITCHYARD=1: a Go process
 * (src/server/switchyard) owns the public port and forwards every request,
 * unchanged, to Node on a private loopback port.
 *
 *   client ──► switchyard :3000 ──► Node 127.0.0.1:<OS-chosen>
 *
 * Node is the parent. Switchyard exits when Node closes its stdin, and Node
 * exits 1 if Switchyard dies.
 */
export declare function isSwitchyardEnabled(): boolean;
export declare function startSwitchyard(options: StartServerOptions): Promise<StartServerResult>;
