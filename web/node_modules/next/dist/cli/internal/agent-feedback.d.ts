import type { ChildProcess, SpawnOptions } from 'child_process';
import { type Readable } from 'stream';
type SpawnReviewForm = (command: string, args: string[], options: SpawnOptions) => ChildProcess;
type FeedbackInput = Readable & {
    isTTY?: boolean;
};
export type NextFeedbackOptions = {
    dryRun?: boolean;
};
export declare function resolveAgentFeedbackReport(encodedReport: string | undefined, input?: FeedbackInput): Promise<string>;
export declare function agentFeedbackReviewUrl(encodedReport: string): string;
export declare function openAgentFeedbackReviewForm(url: string, platform?: NodeJS.Platform, spawnReviewForm?: SpawnReviewForm): Promise<void>;
export declare function nextFeedback(encodedReport: string | undefined, options?: NextFeedbackOptions, openReviewForm?: (url: string) => Promise<void>, input?: FeedbackInput): Promise<void>;
export {};
