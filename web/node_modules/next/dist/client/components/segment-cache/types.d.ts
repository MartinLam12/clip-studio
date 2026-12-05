/**
 * Shared types and constants for the Segment Cache.
 */
export declare const enum NavigationResultTag {
    MPA = 0,
    Success = 1,
    NoOp = 2,
    Async = 3
}
/**
 * The priority of the prefetch task. Higher numbers are higher priority.
 */
export declare const enum PrefetchPriority {
    /**
     * Assigned to the most recently hovered/touched link. Special network
     * bandwidth is reserved for this task only. There's only ever one Intent-
     * priority task at a time; when a new Intent task is scheduled, the previous
     * one is bumped down to Default.
     */
    Intent = 2,
    /**
     * The default priority for prefetch tasks.
     */
    Default = 1,
    /**
     * Assigned to tasks when they spawn non-blocking background work, like
     * revalidating a partially cached entry to see if more data is available.
     */
    Background = 0
}
/**
 * How far a render went, in the app's public stages (not the server's
 * render stages). Each stage includes everything before it. A link asks for a
 * stage; a cache entry records the stage its payload reached.
 *
 * Ordered, so two stages can be compared. Never compare a stage with a
 * `Completeness`.
 */
export declare const enum AppStage {
    Shell = 0,
    Prefetch = 1,
    Navigation = 2
}
/**
 * What's still missing at an entry's stage. Each level promises everything
 * the previous one does.
 *
 * Ordered, so two values can be compared. Never compare it with an
 * `AppStage`.
 */
export declare const enum Completeness {
    NeedsRuntime = 0,
    CacheComplete = 1,
    FullyComplete = 2
}
