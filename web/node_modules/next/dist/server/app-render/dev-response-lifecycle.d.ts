import type { BaseNextResponse } from '../base-http';
/** Live response observations used only by development rendering. */
export type DevResponseLifecycle = {
    getCloseSignal(): AbortSignal;
    waitForFinish(): Promise<boolean>;
    isFinished(): boolean;
};
/** Bind capabilities without observing the response or registering listeners yet. */
export declare function createDevResponseLifecycle(res: BaseNextResponse): DevResponseLifecycle | null;
