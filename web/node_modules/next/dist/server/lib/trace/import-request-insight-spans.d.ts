import { type LocalSpanBatch, type LocalSpanParent } from './span-store';
import type { RequestInsightsIdentity } from './request-insights-identity';
export declare function importRequestInsightSpans(identity: RequestInsightsIdentity, parent: LocalSpanParent, batch: LocalSpanBatch): void;
