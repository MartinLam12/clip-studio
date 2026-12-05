import type { InstrumentationOnRequestError } from '../server/instrumentation/types';
type CombinedInstrumentation = {
    register(): Promise<void>;
    onRequestError(...args: Parameters<InstrumentationOnRequestError>): Promise<void>;
};
/**
 * Combines the `instrumentationInject` modules and the project's own
 * instrumentation file into one instrumentation module. `register` runs every
 * module's export in array order. `onRequestError` runs them concurrently, so
 * one handler can't hold up another. A hook that throws, or a module with
 * top-level await that fails to load, does not stop the others. Errors are
 * rethrown after all have run.
 */
export declare function combineInstrumentation(modules: readonly unknown[]): CombinedInstrumentation;
export {};
