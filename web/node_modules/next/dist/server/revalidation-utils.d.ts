import type { WorkStore } from './app-render/work-async-storage.external';
/** Run a callback, and execute any *new* revalidations added during its runtime. */
export declare function withExecuteRevalidates<T>(store: WorkStore | undefined, callback: () => Promise<T>): Promise<T>;
export type RevalidationState = Required<Pick<WorkStore, 'pendingRevalidatedTags' | 'pendingRevalidates' | 'pendingRevalidateWrites'>>;
export declare function cloneRevalidationState(store: WorkStore): RevalidationState;
export declare function diffRevalidationState(prev: RevalidationState, curr: RevalidationState): RevalidationState;
export declare function executeRevalidates(workStore: WorkStore, state?: RevalidationState): false | Promise<void>;
