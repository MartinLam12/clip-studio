var _process_env_NODE_OPTIONS;
import * as module from 'module';
import * as process from 'process';
import { patchErrorInspectNodeJS } from '../patch-error-inspect';
const sourceMappingEnabled = // @ts-expect-error Node.js 22+ only
typeof module.getSourceMapsSupport === 'function' ? module.getSourceMapsSupport().enabled : ((_process_env_NODE_OPTIONS = process.env.NODE_OPTIONS) == null ? void 0 : _process_env_NODE_OPTIONS.includes('--enable-source-maps')) || process.execArgv.includes('--enable-source-maps');
if (sourceMappingEnabled) {
    patchErrorInspectNodeJS(globalThis.Error);
} else {
// leave Errors untouched if source maps are disabled.
// We're likely in a prod server where sourcemapping is done lazily when logs
// are inspected so ignore-listing would permanently hide these frames.
}

//# sourceMappingURL=error-inspect.js.map