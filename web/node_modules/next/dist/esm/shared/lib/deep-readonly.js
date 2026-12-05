/**
 * A type that represents a deeply readonly object. This is similar to
 * TypeScript's `Readonly` type, but it recursively applies the `readonly`
 * modifier to all properties of an object and all elements of arrays.
 */ /**
 * The type returned by `deepFreezePlainValues`. Functions and classes used as
 * values keep their own types; everything else is deeply readonly. Class
 * instances are typed readonly too even though they are not frozen, because
 * they cannot be told apart from plain objects at the type level; that is
 * stricter than their runtime behavior, never looser.
 */ export { };

//# sourceMappingURL=deep-readonly.js.map