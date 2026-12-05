function getAppPageModule() {
    if (process.env.NEXT_MINIMAL) {
        throw new Error("Can't use lazyPrerenderAppPage in minimal mode");
    } else {
        return require('./module.compiled');
    }
}
export const lazyPrerenderAppPage = (...args)=>{
    const prerender = getAppPageModule().prerenderToHTMLOrFlight;
    return prerender(...args);
};

//# sourceMappingURL=module.render.js.map