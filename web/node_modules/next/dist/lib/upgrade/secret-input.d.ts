export declare function withHiddenInput<T>({ task, input, output, }: {
    task: (read: (label: string) => Promise<string | null>) => Promise<T>;
    input: NodeJS.ReadStream;
    output: NodeJS.WriteStream;
}): Promise<T>;
