/**
 * Deep-copies plain objects and arrays so the copy can be modified without
 * affecting the original. Functions and class instances are kept by reference,
 * a `RegExp` is recreated, and getters and setters are copied as they are.
 * Unlike `structuredClone`, it does not throw on functions or class instances,
 * which config values can contain.
 */
export declare function cloneObject<T>(obj: T): T;
