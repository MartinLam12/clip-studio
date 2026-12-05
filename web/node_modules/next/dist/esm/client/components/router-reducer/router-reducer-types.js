export const ACTION_REFRESH = 'refresh';
export const ACTION_NAVIGATE = 'navigate';
export const ACTION_RESTORE = 'restore';
export const ACTION_SERVER_PATCH = 'server-patch';
export const ACTION_HMR_REFRESH = 'hmr-refresh';
export const ACTION_SERVER_ACTION = 'server-action';
/**
 * PrefetchKind defines the type of prefetching that should be done.
 * - `auto` - if the page is dynamic, prefetch the page data partially, if static prefetch the page data fully.
 * - `full` - prefetch the page data fully.
 * - `shell` - the same as `auto`, named after the stage it prefetches.
 * - `prefetch` - the same as `full`, named after the stage it prefetches.
 * - `navigation` - prefetch up to where `navigation()` resolves. Without
 *   Partial Prefetching, this is the same as `full`.
 */ export var PrefetchKind = /*#__PURE__*/ function(PrefetchKind) {
    PrefetchKind["AUTO"] = "auto";
    PrefetchKind["FULL"] = "full";
    PrefetchKind["SHELL"] = "shell";
    PrefetchKind["PREFETCH"] = "prefetch";
    PrefetchKind["NAVIGATION"] = "navigation";
    return PrefetchKind;
}({});
/**
 * Controls the scroll behavior for a navigation.
 */ export var ScrollBehavior = /*#__PURE__*/ function(ScrollBehavior) {
    /** Use per-node ScrollRef to decide whether to scroll. */ ScrollBehavior[ScrollBehavior["Default"] = 0] = "Default";
    /** Suppress scroll entirely (e.g. scroll={false} on Link or router.push). */ ScrollBehavior[ScrollBehavior["NoScroll"] = 1] = "NoScroll";
    return ScrollBehavior;
}({});

//# sourceMappingURL=router-reducer-types.js.map