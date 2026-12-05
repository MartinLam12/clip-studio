/**
 * Shared protocol logic for both child_process and worker_threads child files.
 *
 * The only difference between the two child variants is how they send/receive
 * messages and how they "exit" (remove the listener vs process.exit). This
 * module captures all the shared logic: module loading, method execution,
 * setup/teardown orchestration, and error serialization.
 */
import { type ChildMessage } from './types';
/** Transport abstraction: how the child sends messages back to the parent */
export interface ChildTransport {
    send(message: unknown[]): void;
    /** Called when the child should stop listening (e.g. after END) */
    disconnect(): void;
}
/**
 * Create a message listener that handles the parent→child protocol.
 *
 * Call the returned function with each incoming `ChildMessage`. It handles
 * INITIALIZE, CALL, and END internally, using the provided `transport` to
 * reply.
 *
 * An optional `onInitialize` hook is called after INITIALIZE, before any CALL.
 */
export declare function createMessageHandler(transport: ChildTransport, onInitialize?: (message: ChildMessage) => void): (message: ChildMessage) => void;
