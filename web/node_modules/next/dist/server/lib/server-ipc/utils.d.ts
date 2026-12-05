export declare const ipcForbiddenHeaders: string[];
export declare const actionsForbiddenHeaders: string[];
export declare const filterReqHeaders: (headers: Record<string, undefined | string | number | string[]>, forbiddenHeaders: string[]) => Record<string, undefined | string | string[]>;
/** Request headers Node removes from every client request. */
export declare const INTERNAL_HEADERS: string[];
export declare const filterInternalHeaders: (headers: Record<string, undefined | string | string[]>) => void;
