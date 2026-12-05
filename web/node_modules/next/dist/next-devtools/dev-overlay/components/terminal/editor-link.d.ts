type EditorLinkProps = {
    file: string;
    isSourceFile: boolean;
    location?: {
        line: number;
        column: number;
    };
};
export declare function EditorLink({ file, location }: EditorLinkProps): import("react").JSX.Element;
export declare const EDITOR_LINK_STYLES = "\n  [data-with-open-in-editor-link] {\n    display: flex;\n    align-items: center;\n    flex-wrap: wrap;\n    gap: 8px;\n    margin-top: 8px;\n    white-space: normal;\n    overflow-wrap: anywhere;\n  }\n  [data-with-open-in-editor-link-import-trace] {\n    margin-left: 16px;\n  }\n";
export {};
