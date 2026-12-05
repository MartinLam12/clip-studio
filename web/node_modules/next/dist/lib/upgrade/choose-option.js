"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "chooseOption", {
    enumerable: true,
    get: function() {
        return chooseOption;
    }
});
const _cliselect = /*#__PURE__*/ _interop_require_default(require("next/dist/compiled/cli-select"));
const _log = /*#__PURE__*/ _interop_require_wildcard(require("../../build/output/log"));
const _picocolors = require("../picocolors");
function _interop_require_default(obj) {
    return obj && obj.__esModule ? obj : {
        default: obj
    };
}
function _getRequireWildcardCache(nodeInterop) {
    if (typeof WeakMap !== "function") return null;
    var cacheBabelInterop = new WeakMap();
    var cacheNodeInterop = new WeakMap();
    return (_getRequireWildcardCache = function(nodeInterop) {
        return nodeInterop ? cacheNodeInterop : cacheBabelInterop;
    })(nodeInterop);
}
function _interop_require_wildcard(obj, nodeInterop) {
    if (!nodeInterop && obj && obj.__esModule) {
        return obj;
    }
    if (obj === null || typeof obj !== "object" && typeof obj !== "function") {
        return {
            default: obj
        };
    }
    var cache = _getRequireWildcardCache(nodeInterop);
    if (cache && cache.has(obj)) {
        return cache.get(obj);
    }
    var newObj = {
        __proto__: null
    };
    var hasPropertyDescriptor = Object.defineProperty && Object.getOwnPropertyDescriptor;
    for(var key in obj){
        if (key !== "default" && Object.prototype.hasOwnProperty.call(obj, key)) {
            var desc = hasPropertyDescriptor ? Object.getOwnPropertyDescriptor(obj, key) : null;
            if (desc && (desc.get || desc.set)) {
                Object.defineProperty(newObj, key, desc);
            } else {
                newObj[key] = obj[key];
            }
        }
    }
    newObj.default = obj;
    if (cache) {
        cache.set(obj, newObj);
    }
    return newObj;
}
// Input the terminal buffered before a menu opened reaches it at once.
const staleInputMs = 100;
async function chooseOption({ question, values, defaultValue, firstPrompt }) {
    _log.bootstrap('');
    _log.bootstrap(`  ${question}`);
    _log.bootstrap(`  ${(0, _picocolors.dim)(`Use ↑/↓ to choose, Enter to confirm, or Esc to ${firstPrompt ? 'cancel' : 'go back'}.`)}\n`);
    let interrupted = false;
    const openedAt = Date.now();
    const onKeypress = (_text, key)=>{
        if (key.ctrl && key.name === 'c') {
            interrupted = true;
        }
        // Enter typed while the terminal is in normal mode arrives as a line feed.
        // One that arrives as the menu opens was typed before it, while no menu
        // was showing, so it must not confirm a choice the user has not seen.
        if (key.name === 'enter' && Date.now() - openedAt >= staleInputMs) {
            process.stdin.emit('keypress', '\r', {
                ...key,
                name: 'return'
            });
        }
    };
    process.stdin.on('keypress', onKeypress);
    // An agent CLI started by `next upgrade` can put the shared terminal back
    // in normal mode while a menu is open; arrows then wait for Enter, which
    // arrives as a line feed the menu ignores. Keep raw mode while it is open.
    // Node skips setting a mode it thinks is already set, so toggle.
    const reassert = setInterval(()=>{
        if (process.stdin.isTTY && process.stdin.isRaw) {
            process.stdin.setRawMode(false);
            process.stdin.setRawMode(true);
        }
    }, 200);
    reassert.unref();
    try {
        const { id } = await (0, _cliselect.default)({
            values,
            defaultValue,
            selected: (0, _picocolors.cyan)('❯'),
            unselected: ' ',
            indentation: 2,
            // The menu erases itself by counting lines, so an option that wraps in a
            // narrow terminal would leave rows behind. Keep each option on one row,
            // after the indentation and the marker.
            valueRenderer: (value, selected)=>{
                const width = (process.stdout.columns || 80) - 5;
                const line = value.length <= width ? value : `${value.slice(0, Math.max(width - 1, 1)).trimEnd()}…`;
                return selected ? (0, _picocolors.cyan)((0, _picocolors.bold)(line)) : line;
            }
        });
        if (typeof id !== 'string') {
            return undefined;
        }
        _log.bootstrap(`  ${(0, _picocolors.cyan)('❯')} ${(0, _picocolors.cyan)((0, _picocolors.bold)(values[id]))}`);
        return id;
    } catch (error) {
        if (error !== undefined) {
            throw error;
        }
        return interrupted ? null : undefined;
    } finally{
        clearInterval(reassert);
        process.stdin.removeListener('keypress', onKeypress);
    }
}

//# sourceMappingURL=choose-option.js.map