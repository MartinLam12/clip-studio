"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
Object.defineProperty(exports, "lazyPrerenderAppPage", {
    enumerable: true,
    get: function() {
        return lazyPrerenderAppPage;
    }
});
function getAppPageModule() {
    if (process.env.NEXT_MINIMAL) {
        throw new Error("Can't use lazyPrerenderAppPage in minimal mode");
    } else {
        return require('./module.compiled');
    }
}
const lazyPrerenderAppPage = (...args)=>{
    const prerender = getAppPageModule().prerenderToHTMLOrFlight;
    return prerender(...args);
};

//# sourceMappingURL=module.render.js.map