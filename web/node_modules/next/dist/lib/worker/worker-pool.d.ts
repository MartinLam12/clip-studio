import { PassThrough } from 'stream';
/**
 * Error thrown when a worker process exits unexpectedly (non-zero exit code
 * or signal). Callers can use `instanceof WorkerExitError` to distinguish
 * worker crashes from errors thrown by worker methods.
 */
export declare class WorkerExitError extends Error {
    code: number | null;
    signal: string | null;
    constructor(code: number | null, signal: string | null, workerName?: string);
}
export interface WorkerPoolOptions {
    /** Absolute path to the worker module */
    workerPath: string;
    /** Maximum number of workers to spawn */
    maxWorkers: number;
    /**
     * Maximum concurrent calls per worker (default: 1).
     * A new worker is spawned when all existing workers are at this limit
     * (up to maxWorkers). Beyond that, tasks are queued in FIFO order.
     */
    concurrencyPerWorker?: number;
    /** Use worker_threads instead of child_process (default: false) */
    enableWorkerThreads?: boolean;
    /**
     * When using worker_threads, JSON round-trip call arguments before posting
     * them so non-serializable values (e.g. functions) are stripped instead of
     * making structured clone throw, matching child_process behaviour. Set to
     * false to pass arguments through structured clone unchanged, e.g. to send
     * a `SharedArrayBuffer` or typed arrays. Has no effect for child_process
     * workers. (default: true)
     */
    sanitizeArgs?: boolean;
    /** Options for child_process.fork() or worker_threads.Worker */
    forkOptions?: {
        env?: Partial<NodeJS.ProcessEnv>;
        execArgv?: string[];
    };
    /**
     * The leading part of `forkOptions.execArgv` that is inherited from the
     * parent's `process.execArgv` (the rest was requested by the caller). A
     * worker thread that rejects some of these flags is created again without
     * them, since they already apply to the whole process. Rejected requested
     * flags are an error. (default: none inherited)
     */
    inheritedExecArgv?: readonly string[];
    /** Arguments passed to the optional setup() function in the worker module */
    setupArgs?: unknown[];
    /**
     * Maximum number of workers that can be in the "booting" state at once.
     * A worker is booting from the moment it is spawned until it sends a
     * PARENT_MESSAGE_READY after loading its module and running setup().
     * This prevents resource contention when many tasks arrive simultaneously.
     * (default: Math.ceil(maxWorkers / 4))
     */
    maxBootingWorkers?: number;
    /**
     * Per-worker inactivity timeout in milliseconds. When a worker with
     * in-flight requests doesn't report any activity (message completion or
     * custom activity message) within this window, it is killed and a
     * replacement is spawned. (default: no timeout)
     */
    timeout?: number;
    /** Called when any worker reports activity (used for progress indicators) */
    onActivity?: () => void;
    /** Called when a worker process exits unexpectedly */
    onWorkerExit?: (code: number | null, signal: string | null) => void;
    /** Called when a worker sends a custom message */
    onCustomMessage?: (message: unknown) => void;
}
/**
 * Low-level worker pool that manages process/thread lifecycle, task dispatch,
 * and queue draining. Workers are spawned lazily on the first dispatch and
 * scale up to `maxWorkers`. Use `dispatch()` to call exported functions in the
 * worker module and `shutdown()` or `shutdownNow()` to shut down.
 */
export declare class WorkerPool {
    private _options;
    /** All workers currently alive (booting, running, or shutting down) */
    private _allWorkers;
    /** Workers in RUNNING state with available concurrency slots */
    private _availableWorkers;
    /** FIFO queue of tasks waiting for a worker with available capacity */
    private _taskQueue;
    /** Monotonically increasing counter for correlating requests to responses */
    private _nextRequestId;
    /** Set to true once `shutdown()` or `shutdownNow()` is called; prevents new dispatches */
    private _ending;
    /** Number of workers currently in the booting state */
    private _bootingCount;
    /**
     * Workers that exited or timed out before PARENT_MESSAGE_READY since the
     * last one that became ready. Bounds respawning when workers can't boot.
     */
    private _consecutiveBootFailures;
    /** Merged stdout from all workers, piped through a PassThrough stream */
    private _stdout;
    /** Merged stderr from all workers, piped through a PassThrough stream */
    private _stderr;
    /** Interval handle for periodic timeout checks (null when timeout is disabled) */
    private _timeoutInterval;
    /**
     * Create a new pool. No workers are spawned until the first `dispatch()` call.
     * Validates options and applies defaults for optional fields.
     */
    constructor(options: WorkerPoolOptions);
    /**
     * Dispatch a method call to a worker.
     *
     * Workers are spawned lazily: the first dispatch creates the first worker,
     * subsequent dispatches reuse existing workers or spawn new ones up to
     * `maxWorkers`. When every worker is at its `concurrencyPerWorker` limit
     * the task is placed in a FIFO queue and drained as workers complete calls.
     */
    dispatch(method: string, args: unknown[]): Promise<unknown>;
    /** Returns the merged stdout stream from all worker processes */
    getStdout(): PassThrough;
    /** Returns the merged stderr stream from all worker processes */
    getStderr(): PassThrough;
    /** Returns the number of currently alive workers (including booting ones) */
    getWorkerCount(): number;
    /**
     * Gracefully shut down all workers.
     *
     * Sends CHILD_MESSAGE_END to each worker, waits for exit (with a
     * FORCE_EXIT_DELAY safety timeout, or CPU_PROFILE_FORCE_EXIT_DELAY while
     * CPU profiling), waits for the worker's stdout/stderr to be fully
     * forwarded (bounded by the same delay), and rejects any queued or
     * in-flight requests that haven't completed.
     */
    shutdown(): Promise<{
        forceExited: boolean;
    }>;
    /**
     * Wait until an exited worker's stdout/stderr have ended, so all of their
     * output is forwarded to the merged pool streams. Gives up after
     * `timeoutMs`, e.g. when a grandchild process inherited the pipe and keeps
     * it open; the streams are then detached (later output is discarded instead
     * of being written to the ended pool streams) and unref'd, so the open pipe
     * doesn't keep the parent process alive.
     */
    private _drainOutput;
    /**
     * Force-kill all workers immediately.
     * All in-flight requests and queued tasks are rejected.
     */
    shutdownNow(): void;
    /** Pick a RUNNING worker with available concurrency slots (O(1) from set) */
    private _findAvailableWorker;
    /**
     * `execArgv` for worker threads, once known to be accepted. `null` until the
     * first thread is created.
     */
    private _threadExecArgv;
    /**
     * Create a worker thread. Threads reject V8 and per-process flags in an
     * explicit `execArgv` (ERR_WORKER_INVALID_EXEC_ARGV), although they accept
     * them when inheriting the parent's flags (`execArgv: undefined`). When all
     * rejected flags are inherited from the parent (`inheritedExecArgv`), they
     * already apply to the whole process, so they're dropped and the thread is
     * created once more. Anything else (a rejected flag the caller requested,
     * an unrecognized error message, or a rejected retry) is thrown: falling
     * back to inheriting would silently drop requested flags and bring back
     * debugger flags.
     */
    private _createThread;
    private _newThread;
    /**
     * If `err` rejects only flags in the inherited part of `execArgv`, returns
     * `execArgv` without them; otherwise `undefined`.
     */
    private _withoutRejectedInheritedFlags;
    /** Spawn a new worker process/thread and register it with the pool. */
    private _spawnWorker;
    /** Assign a unique request ID, store the promise callbacks, and send a CALL message to the worker */
    private _sendCall;
    /** Route an incoming IPC message from a worker to the appropriate handler (OK, CLIENT_ERROR, SETUP_ERROR, CUSTOM, READY, LOAD_ERROR) */
    private _handleMessage;
    /**
     * Reconstruct an Error from a CLIENT_ERROR message.
     * If the child sent errorProperties (extra fields like `code`), they are
     * copied onto the error instance. A thrown non-object value (e.g. a string)
     * is passed through as-is.
     */
    private _deserializeError;
    /**
     * Handle a worker exit. During graceful shutdown, just reject lingering
     * requests. Otherwise, reject in-flight requests with WorkerExitError,
     * remove the worker, and drain queued tasks to remaining workers.
     */
    private _handleExit;
    /**
     * A worker exited or timed out before PARENT_MESSAGE_READY. A booting
     * worker has no requests yet, so the calls waiting for it are still queued.
     * Replace it, up to MAX_CONSECUTIVE_BOOT_FAILURES times in a row. After
     * that, stop respawning: queued tasks wait for a worker that is still alive
     * (e.g. a healthy running one), or are rejected with `error` when none is
     * left, so the caller (e.g. Worker's `maxRetries`) can decide what to do.
     */
    private _handleBootFailure;
    /**
     * Handle a worker whose module failed to load (require() threw). Unlike a
     * setup() failure the worker can't serve any CALL, so reject its in-flight
     * requests with the load error, then remove and kill the worker. Queued
     * tasks are rejected too if no other worker is left to run them. Its exit
     * is expected: it isn't reported via onWorkerExit or respawned. A later
     * dispatch() spawns a fresh worker.
     */
    private _handleLoadError;
    /**
     * Handle errors on the child process itself (e.g. ENOMEM, EMFILE, failed
     * to spawn). These are distinct from errors thrown by worker code.
     * Rejects in-flight requests, then removes and kills the worker. Its exit
     * is expected: it isn't reported via onWorkerExit or respawned, since the
     * error likely indicates a system-level problem that would affect new
     * workers too. Queued tasks are rejected if no other worker is left to run
     * them.
     */
    private _handleSpawnError;
    /** Reject all queued tasks with `error` when no worker is left to run them */
    private _rejectQueueIfNoWorkers;
    /** Drain as many queued tasks as a single worker can accept */
    private _drainQueue;
    /** Whether the pool has capacity to spawn another worker (under both maxWorkers and maxBootingWorkers limits) */
    private _canSpawnWorker;
    /**
     * Called when a worker transitions from booting to ready.
     * Adds it to the available set, drains queued tasks into it, then spawns
     * additional workers for remaining queued tasks (now that a booting slot freed up).
     */
    private _onWorkerReady;
    /**
     * Spawn new workers for queued tasks, respecting both maxWorkers and
     * maxBootingWorkers limits. Workers start in booting state; queued tasks
     * will be dispatched to them once they send PARENT_MESSAGE_READY.
     */
    private _spawnForQueuedTasks;
    /** Update a worker's activity timestamp and notify the caller */
    private _reportActivity;
    /**
     * Periodic check for workers that have timed out. A RUNNING worker is
     * considered timed out when it has in-flight requests and hasn't reported
     * activity within the configured timeout window. A BOOTING worker is
     * considered timed out when it hasn't sent PARENT_MESSAGE_READY within
     * the same window (e.g. a hung setup()). Only the affected worker is
     * killed and replaced — other workers are unaffected.
     */
    private _checkTimeouts;
    /**
     * Kill a single worker that has timed out. Rejects its in-flight requests,
     * removes it from the pool, and spawns replacements for any queued tasks.
     */
    private _handleWorkerTimeout;
    /** Stop the timeout check interval */
    private _clearTimeoutInterval;
    /** Add a worker to the available set if it is RUNNING and has capacity */
    private _markAvailableIfRunning;
    /** Reject all in-flight requests on a worker and clear the map */
    private _rejectActiveRequests;
}
