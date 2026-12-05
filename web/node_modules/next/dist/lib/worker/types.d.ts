/** Load the worker module and optionally call its setup() function */
export declare const CHILD_MESSAGE_INITIALIZE = 0;
/** Invoke an exported method in the worker module */
export declare const CHILD_MESSAGE_CALL = 1;
/** Gracefully shut down the worker process */
export declare const CHILD_MESSAGE_END = 2;
/** A CALL completed successfully — carries the return value */
export declare const PARENT_MESSAGE_OK = 0;
/** A CALL threw an error — carries serialized error details */
export declare const PARENT_MESSAGE_CLIENT_ERROR = 1;
/** The setup() function threw (or isn't a function) during initialization; the module is loaded */
export declare const PARENT_MESSAGE_SETUP_ERROR = 2;
/** An arbitrary message sent by the worker via process.send() */
export declare const PARENT_MESSAGE_CUSTOM = 3;
/** The worker has finished loading its module and running setup() */
export declare const PARENT_MESSAGE_READY = 4;
/** Loading (require) the worker module threw; the worker can't handle CALLs */
export declare const PARENT_MESSAGE_LOAD_ERROR = 5;
export type ChildMessageInitialize = [
    type: typeof CHILD_MESSAGE_INITIALIZE,
    workerPath: string,
    setupArgs: unknown[]
];
export type ChildMessageCall = [
    type: typeof CHILD_MESSAGE_CALL,
    requestId: number,
    methodName: string,
    args: unknown[]
];
export type ChildMessageEnd = [type: typeof CHILD_MESSAGE_END];
export type ChildMessage = ChildMessageInitialize | ChildMessageCall | ChildMessageEnd;
export type ParentMessageOk = [
    type: typeof PARENT_MESSAGE_OK,
    requestId: number,
    result: unknown
];
export type ParentMessageClientError = [
    type: typeof PARENT_MESSAGE_CLIENT_ERROR,
    requestId: number,
    errorName: string,
    errorMessage: string,
    errorStack: string | undefined,
    errorProperties: Record<string, unknown> | unknown
];
export type ParentMessageSetupError = [
    type: typeof PARENT_MESSAGE_SETUP_ERROR,
    errorName: string,
    errorMessage: string,
    errorStack: string | undefined
];
export type ParentMessageCustom = [
    type: typeof PARENT_MESSAGE_CUSTOM,
    payload: unknown
];
export type ParentMessageReady = [type: typeof PARENT_MESSAGE_READY];
export type ParentMessageLoadError = [
    type: typeof PARENT_MESSAGE_LOAD_ERROR,
    errorName: string,
    errorMessage: string,
    errorStack: string | undefined
];
export type ParentMessage = ParentMessageOk | ParentMessageClientError | ParentMessageSetupError | ParentMessageCustom | ParentMessageReady | ParentMessageLoadError;
