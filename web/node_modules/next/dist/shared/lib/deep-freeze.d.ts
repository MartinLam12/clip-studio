import type { DeepReadonly, DeepReadonlyPlainValues } from './deep-readonly';
/**
 * Recursively freezes an object and all of its properties. This prevents the
 * object from being modified at runtime. When the JS runtime is running in
 * strict mode, any attempts to modify a frozen object will throw an error.
 *
 * @see https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Object/freeze
 * @param obj The object to freeze.
 */
export declare function deepFreeze<T extends object>(obj: T): DeepReadonly<T>;
/**
 * Like `deepFreeze`, but only freezes plain objects and arrays. Other objects,
 * such as `RegExp`, `URL` or user class instances, are left as they are,
 * together with everything they reference, because freezing them can break
 * them: a global `RegExp` writes `lastIndex` on every `test()` and `exec()`.
 *
 * Use this for values that can contain user-provided objects, such as the
 * loaded next.config. JSON data, like manifests, can use `deepFreeze`.
 *
 * @param obj The object to freeze.
 */
export declare function deepFreezePlainValues<T extends object>(obj: T): DeepReadonlyPlainValues<T>;
