import type { IncomingMessage } from 'http';
import type { BaseNextRequest } from '../base-http';
import type { NextRequest } from '../web/exports';
export type ServerActionRequestMetadata = {
    readonly actionId: string | null;
    readonly isURLEncodedAction: boolean;
    readonly isMultipartAction: boolean;
    readonly isFetchAction: boolean;
    readonly isPossibleServerAction: boolean;
};
export declare function getServerActionRequestMetadata(req: Pick<IncomingMessage | BaseNextRequest | NextRequest, 'headers' | 'method'>): ServerActionRequestMetadata;
export declare function getIsPossibleServerAction(req: IncomingMessage | BaseNextRequest | NextRequest): boolean;
