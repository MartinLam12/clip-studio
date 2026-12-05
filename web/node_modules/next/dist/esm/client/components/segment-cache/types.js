/**
 * Shared types and constants for the Segment Cache.
 */ export var NavigationResultTag = /*#__PURE__*/ function(NavigationResultTag) {
    NavigationResultTag[NavigationResultTag["MPA"] = 0] = "MPA";
    NavigationResultTag[NavigationResultTag["Success"] = 1] = "Success";
    NavigationResultTag[NavigationResultTag["NoOp"] = 2] = "NoOp";
    NavigationResultTag[NavigationResultTag["Async"] = 3] = "Async";
    return NavigationResultTag;
}({});
/**
 * The priority of the prefetch task. Higher numbers are higher priority.
 */ export var PrefetchPriority = /*#__PURE__*/ function(PrefetchPriority) {
    /**
   * Assigned to the most recently hovered/touched link. Special network
   * bandwidth is reserved for this task only. There's only ever one Intent-
   * priority task at a time; when a new Intent task is scheduled, the previous
   * one is bumped down to Default.
   */ PrefetchPriority[PrefetchPriority["Intent"] = 2] = "Intent";
    /**
   * The default priority for prefetch tasks.
   */ PrefetchPriority[PrefetchPriority["Default"] = 1] = "Default";
    /**
   * Assigned to tasks when they spawn non-blocking background work, like
   * revalidating a partially cached entry to see if more data is available.
   */ PrefetchPriority[PrefetchPriority["Background"] = 0] = "Background";
    return PrefetchPriority;
}({});
/**
 * How far a render went, in the app's public stages (not the server's
 * render stages). Each stage includes everything before it. A link asks for a
 * stage; a cache entry records the stage its payload reached.
 *
 * Ordered, so two stages can be compared. Never compare a stage with a
 * `Completeness`.
 */ export var AppStage = /*#__PURE__*/ function(AppStage) {
    // The app shell: shared by every link to the route, so param-dependent
    // content is reduced to fallbacks.
    AppStage[AppStage["Shell"] = 0] = "Shell";
    // Up to where `prefetch()` resolves.
    AppStage[AppStage["Prefetch"] = 1] = "Prefetch";
    // Up to where `navigation()` resolves: what a navigation renders,
    // minus dynamic holes.
    AppStage[AppStage["Navigation"] = 2] = "Navigation";
    return AppStage;
}({});
/**
 * What's still missing at an entry's stage. Each level promises everything
 * the previous one does.
 *
 * Ordered, so two values can be compared. Never compare it with an
 * `AppStage`.
 */ export var Completeness = /*#__PURE__*/ function(Completeness) {
    // Static content only. A runtime prefetch at this stage could add content.
    Completeness[Completeness["NeedsRuntime"] = 0] = "NeedsRuntime";
    // Everything cacheable up to this stage is present. Only dynamic holes are
    // left, which prefetches never fill.
    Completeness[Completeness["CacheComplete"] = 1] = "CacheComplete";
    // Nothing extra to request during a navigation: a segment with no holes, a
    // legacy full or loading-boundary prefetch, or a back/forward cache entry.
    // Implies the navigation stage.
    Completeness[Completeness["FullyComplete"] = 2] = "FullyComplete";
    return Completeness;
}({});

//# sourceMappingURL=types.js.map