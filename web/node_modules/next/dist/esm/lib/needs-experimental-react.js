// Keep in sync with Turbopack's experimental React switch: file://./../../../../crates/next-core/src/next_config.rs
export function needsExperimentalReact(config) {
    const { blockingSSR, taint, transitionIndicator, gestureTransition, hydrationChangeEvent, externalBrowserRuntime } = config.experimental || {};
    return Boolean(blockingSSR || taint || transitionIndicator || gestureTransition || hydrationChangeEvent || externalBrowserRuntime);
}

//# sourceMappingURL=needs-experimental-react.js.map