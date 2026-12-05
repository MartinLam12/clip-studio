export declare function chooseOption({ question, values, defaultValue, firstPrompt, }: {
    question: string;
    values: Record<string, string>;
    defaultValue: number;
    firstPrompt: boolean;
}): Promise<string | null | undefined>;
