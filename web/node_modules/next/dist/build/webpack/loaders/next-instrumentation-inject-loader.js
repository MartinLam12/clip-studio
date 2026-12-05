"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "default", {
    enumerable: true,
    get: function() {
        return _default;
    }
});
// Keep in sync with `instrumentation_source` in crates/next-api/src/project.rs.
const NextInstrumentationInjectLoader = function() {
    const { modules } = this.getOptions();
    // Keep package requests intact so webpack's externals handler can apply
    // serverExternalPackages and the built-in opt-out list. The webpack config
    // sets this module's context to the project root before module creation.
    // The project's own `instrumentation` file runs last, or an empty module
    // when there is none (see `create-compiler-aliases.ts`).
    const allModules = [
        ...modules,
        'private-next-instrumentation-user'
    ];
    return `const { combineInstrumentation } = require('next/dist/lib/combine-instrumentation');\n` + `module.exports = combineInstrumentation([${allModules.map((spec)=>`require(${JSON.stringify(spec)})`).join(', ')}]);\n`;
};
const _default = NextInstrumentationInjectLoader;

//# sourceMappingURL=next-instrumentation-inject-loader.js.map