const symbolError = Symbol.for('NextjsError');
export function getErrorSource(error) {
    // TODO(as-any): pre-existing cast, not yet reviewed
    // eslint-disable-next-line @next/internal/no-as-any
    return error[symbolError] || null;
}
export function decorateServerError(error, type) {
    Object.defineProperty(error, symbolError, {
        writable: false,
        enumerable: false,
        configurable: false,
        value: type
    });
}

//# sourceMappingURL=error-source.js.map