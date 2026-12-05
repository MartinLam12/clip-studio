export { WorkerPool, WorkerExitError } from './worker-pool';
export interface WorkerOptions {
    /**
     * Human-readable name for this worker, used in error messages.
     * e.g. "Next.js build worker" produces "Next.js build worker exited with code: ..."
     */
    workerName?: string;
    /**
     * Options for the worker processes/threads. Workers always inherit the
     * parent's environment and flags the way Node.js passes them to a child
     * (CLI flags as CLI flags, `NODE_OPTIONS` as `NODE_OPTIONS`), without
     * debugger flags. These are added on top.
     */
    forkOptions?: {
        /**
         * Environment variables merged into the worker environment. A
         * `NODE_OPTIONS` here replaces the inherited one (debugger flags are still
         * removed); `NODE_OPTIONS: undefined` removes it.
         */
        env?: Partial<NodeJS.ProcessEnv> | undefined;
        /**
         * Extra Node.js flags appended to the worker's `execArgv`. Worker threads
         * reject V8 and per-process flags here (ERR_WORKER_INVALID_EXEC_ARGV).
         */
        execArgv?: string[];
    };
    /**
     * Maximum number of workers to spawn (default: os.cpus().length - 1, minimum 1)
     */
    maxWorkers?: number;
    /**
     * Maximum concurrent calls per worker (default: 1).
     * When all existing workers are at this limit a new worker is spawned
     * (up to `maxWorkers`). Tasks that arrive after all workers are at
     * capacity are placed in a FIFO queue.
     */
    concurrencyPerWorker?: number;
    /**
     * Offset added to the parent's debugger port for child-process workers.
     * When set (including 0) and the parent is debugged with `--inspect` or
     * `--inspect-brk`, workers get the same flag at
     * `parentPort + 1 + debuggerPortOffset` (the command-line address wins over
     * `NODE_OPTIONS`, as in Node.js), plus the parent's `--inspect-publish-uid`.
     * Worker threads never get a debugger flag; they're debugged through the
     * parent's inspector. When `undefined`, workers do not attach a debugger.
     * (default: undefined)
     */
    debuggerPortOffset?: number;
    /**
     * If true, passes `--enable-source-maps` to workers, overriding an
     * inherited `--no-enable-source-maps` (default: false)
     */
    enableSourceMaps?: boolean;
    /**
     * If true, child-process workers don't inherit the parent's
     * `--max-old-space-size` (from NODE_OPTIONS or the CLI). Has no effect on
     * worker threads, which share the parent's V8 flags. (default: false)
     */
    isolatedMemory?: boolean;
    /**
     * Per-worker inactivity timeout in milliseconds. Workers with in-flight
     * requests that don't report activity within this window are killed and
     * replaced individually. Passed through to WorkerPool. (default: no timeout)
     */
    timeout?: number;
    /** Called when a worker reports activity (heartbeat for progress indicators) */
    onActivity?: () => void;
    /** Called to abort the activity indicator (e.g. when workers write to stdout/stderr) */
    onActivityAbort?: () => void;
    /** Called before retrying a method call after a WorkerExitError */
    onRestart?: (method: string, args: any[], attempts: number) => void;
    /** Method names exported by the worker module to expose on this Worker instance */
    exposedMethods: ReadonlyArray<string>;
    /** Use worker_threads instead of child_process (default: false) */
    enableWorkerThreads?: boolean;
    /**
     * JSON round-trip call arguments for worker_threads. Passed through to
     * WorkerPool. (default: true)
     */
    sanitizeArgs?: boolean;
    /** Number of times to retry a call that fails with WorkerExitError (default: 0) */
    maxRetries?: number;
    /**
     * Maximum number of workers booting simultaneously.
     * Passed through to WorkerPool. (default: Math.ceil(maxWorkers / 4))
     */
    maxBootingWorkers?: number;
}
export declare class Worker {
    private _pool;
    private _onActivity;
    private _onActivityAbort;
    /**
     * Tracks whether onActivityAbort has already fired since the last
     * setOnActivityAbort() call. Reset when the caller re-registers the callback
     * so that each new progress spinner gets exactly one abort notification.
     */
    private _activityAborted;
    /**
     * Bound exit handler registered on `process`. Stored so it can be removed
     * when the worker is ended/closed, preventing listener leaks when many
     * Worker instances are created and destroyed during a build.
     */
    private _exitHandler;
    /**
     * Transforms forwarding the pool's stdout/stderr to the parent process.
     * `shutdown()` waits for them so all worker output has been written when
     * it resolves.
     */
    private _outputForwarders;
    constructor(workerPath: string, options: WorkerOptions);
    setOnActivity(onActivity: (() => void) | undefined): void;
    setOnActivityAbort(onActivityAbort: (() => void) | undefined): void;
    /** Remove the `process.on('exit')` handler to prevent listener leaks */
    private _removeExitHandler;
    shutdown(): Promise<{
        forceExited: boolean;
    }>;
    /**
     * Quietly end the worker if it exists
     */
    shutdownNow(): void;
}
