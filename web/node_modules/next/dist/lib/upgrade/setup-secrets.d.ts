export type AgentAuth = 'codex-openai-api-key' | 'claude-anthropic-api-key' | 'codex-ai-gateway-api-key' | 'claude-ai-gateway-api-key' | 'claude-subscription';
type Secret = {
    name: string;
    title: string;
    description: string[];
    label: string;
    createUrl: string;
    createSteps: string[];
    problem: ((value: string) => string | null) | null;
};
type SecretResult = {
    secret: Secret;
    registered: boolean;
};
export declare function setupSecrets({ repo, auth, agentSecret, publishSecret, }: {
    repo: string;
    auth: AgentAuth;
    agentSecret: string;
    publishSecret: string;
}): Secret[];
export declare function registerSecrets({ secrets, repo, isRegistered, register, openUrl, }: {
    secrets: Secret[];
    repo: string;
    isRegistered: (name: string) => boolean | null;
    register: ({ name, value }: {
        name: string;
        value: string;
    }) => string | null;
    openUrl: (url: string) => void;
}): Promise<SecretResult[]>;
export declare function remainingSteps({ results, repo, url, }: {
    results: SecretResult[];
    repo: string;
    url: string;
}): string;
export {};
