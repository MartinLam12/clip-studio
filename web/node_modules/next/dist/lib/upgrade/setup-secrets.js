"use strict";
Object.defineProperty(exports, "__esModule", {
    value: true
});
0 && (module.exports = {
    registerSecrets: null,
    remainingSteps: null,
    setupSecrets: null
});
function _export(target, all) {
    for(var name in all)Object.defineProperty(target, name, {
        enumerable: true,
        get: all[name]
    });
}
_export(exports, {
    registerSecrets: function() {
        return registerSecrets;
    },
    remainingSteps: function() {
        return remainingSteps;
    },
    setupSecrets: function() {
        return setupSecrets;
    }
});
const _log = /*#__PURE__*/ _interop_require_wildcard(require("../../build/output/log"));
const _picocolors = require("../picocolors");
const _chooseoption = require("./choose-option");
const _secretinput = require("./secret-input");
function _getRequireWildcardCache(nodeInterop) {
    if (typeof WeakMap !== "function") return null;
    var cacheBabelInterop = new WeakMap();
    var cacheNodeInterop = new WeakMap();
    return (_getRequireWildcardCache = function(nodeInterop) {
        return nodeInterop ? cacheNodeInterop : cacheBabelInterop;
    })(nodeInterop);
}
function _interop_require_wildcard(obj, nodeInterop) {
    if (!nodeInterop && obj && obj.__esModule) {
        return obj;
    }
    if (obj === null || typeof obj !== "object" && typeof obj !== "function") {
        return {
            default: obj
        };
    }
    var cache = _getRequireWildcardCache(nodeInterop);
    if (cache && cache.has(obj)) {
        return cache.get(obj);
    }
    var newObj = {
        __proto__: null
    };
    var hasPropertyDescriptor = Object.defineProperty && Object.getOwnPropertyDescriptor;
    for(var key in obj){
        if (key !== "default" && Object.prototype.hasOwnProperty.call(obj, key)) {
            var desc = hasPropertyDescriptor ? Object.getOwnPropertyDescriptor(obj, key) : null;
            if (desc && (desc.get || desc.set)) {
                Object.defineProperty(newObj, key, desc);
            } else {
                newObj[key] = obj[key];
            }
        }
    }
    newObj.default = obj;
    if (cache) {
        cache.set(obj, newObj);
    }
    return newObj;
}
function setupSecrets({ repo, auth, agentSecret, publishSecret }) {
    const [owner] = repo.split('/');
    const gatewaySecret = {
        name: agentSecret,
        title: 'Vercel AI Gateway API key',
        label: 'Key',
        createUrl: 'https://vercel.com/d?to=%2F%5Bteam%5D%2F%7E%2Fai-gateway%2Fapi-keys%3FshowCreateKeyModal',
        createSteps: [
            'Create a key, then paste it below.'
        ],
        problem: null
    };
    const agentSecrets = {
        'codex-openai-api-key': {
            name: agentSecret,
            title: 'OpenAI API key',
            description: [
                'An OpenAI API key for the hosted Codex agent.'
            ],
            label: 'Key',
            createUrl: 'https://platform.openai.com/api-keys',
            createSteps: [
                'Create a secret key, then paste it below.'
            ],
            problem: null
        },
        'claude-anthropic-api-key': {
            name: agentSecret,
            title: 'Anthropic API key',
            description: [
                'An Anthropic API key for the hosted Claude Code agent.'
            ],
            label: 'Key',
            createUrl: 'https://platform.claude.com/settings/keys',
            createSteps: [
                'Create a key, then paste it below.'
            ],
            problem: null
        },
        'codex-ai-gateway-api-key': {
            ...gatewaySecret,
            description: [
                'A Vercel AI Gateway API key for the hosted Codex agent.'
            ]
        },
        'claude-ai-gateway-api-key': {
            ...gatewaySecret,
            description: [
                'A Vercel AI Gateway API key for the hosted Claude Code agent.'
            ]
        },
        'claude-subscription': {
            name: agentSecret,
            title: 'Claude subscription token',
            description: [
                'A long-lived token that lets the hosted Claude Code agent use your',
                'Claude subscription.'
            ],
            label: 'Token',
            createUrl: 'https://code.claude.com/docs/en/authentication#generate-a-long-lived-token',
            createSteps: [
                'In another terminal, run claude setup-token, then paste the token below.'
            ],
            // The workflow cannot check a subscription token before the agent runs,
            // so catch a cut or mistyped paste here.
            problem: (value)=>/^[\x21-\x7e]+$/.test(value) ? null : 'This is not a token. It should be one line with no spaces.'
        }
    };
    return [
        // An API key is not checked here: what each provider issues can change,
        // and the workflow checks it with the provider before the agent runs.
        agentSecrets[auth],
        {
            name: publishSecret,
            title: 'Publication token',
            description: [
                'A fine-grained personal access token for this repository with',
                'read and write access to Contents and Pull requests.'
            ],
            label: 'Token',
            // The page GitHub pre-fills from the URL. It cannot pre-fill the
            // repository. The resource owner is left out: users report that a
            // pre-filled owner shows on the page while the token is still created
            // under their own account.
            createUrl: `https://github.com/settings/personal-access-tokens/new?${new URLSearchParams({
                name: `next-upgrade ${repo.split('/')[1]}`.slice(0, 40),
                description: `Opens scheduled Next.js upgrade pull requests in ${repo}`,
                contents: 'write',
                pull_requests: 'write'
            })}`,
            createSteps: [
                'The name and permissions are filled in.',
                `1. Resource owner: ${owner}`,
                `2. Repository access: Only select repositories > ${repo}`,
                '3. Expiration: 90 days or longer. The workflow stops when it expires.',
                '4. Generate token, then paste it below.'
            ],
            problem: (value)=>value.startsWith('github_pat_') ? null : 'This is not a fine-grained token. It should start with github_pat_.'
        }
    ];
}
async function registerSecrets({ secrets, repo, isRegistered, register, openUrl }) {
    // Look every secret up first: a lookup between two hidden inputs would run
    // with the terminal echoing again.
    const lookups = secrets.map((secret)=>isRegistered(secret.name));
    const results = [];
    // Esc in any menu leaves the remaining secrets for later.
    let stopped = false;
    for (const [index, secret] of secrets.entries()){
        const lookup = lookups[index];
        // An unknown lookup stays a step left, so the closing list shows it.
        let registered = lookup === true;
        if (!stopped) {
            _log.bootstrap('');
            _log.bootstrap(`  ${(0, _picocolors.bold)(`Step ${index + 1} of ${secrets.length}: ${secret.title}`)}`);
            for (const line of secret.description){
                _log.bootstrap(`  ${line}`);
            }
            // A registered secret can be the wrong kind, such as an OpenAI key left
            // from an earlier setup that chose Codex, so it can be replaced.
            const later = registered ? 'Keep the registered one' : 'Do it later';
            let choice = await (0, _chooseoption.chooseOption)({
                question: lookup === null ? `Could not check whether ${secret.name} is registered in ${repo}. Registering one replaces any that is there.` : registered ? `${secret.name} is already registered in ${repo}. Keep it only if it holds the ${secret.title}.` : `${secret.name} is not registered in ${repo}.`,
                values: {
                    open: 'Open the page to create one',
                    paste: 'Paste one I already have',
                    later
                },
                defaultValue: registered ? 2 : 0,
                firstPrompt: true
            });
            while(choice === 'open' || choice === 'paste' || choice === 'again'){
                const opening = choice === 'open';
                // Typing stays hidden from here until GitHub has answered.
                const outcome = await (0, _secretinput.withHiddenInput)({
                    input: process.stdin,
                    output: process.stdout,
                    task: async (read)=>{
                        _log.bootstrap('');
                        if (opening) {
                            _log.bootstrap(`  ${(0, _picocolors.dim)('Open')} ${secret.createUrl}`);
                            _log.bootstrap('');
                            for (const line of secret.createSteps){
                                _log.bootstrap(`  ${line}`);
                            }
                            _log.bootstrap('');
                            openUrl(secret.createUrl);
                        } else {
                            _log.bootstrap(`  ${(0, _picocolors.dim)('Paste it below.')}`);
                        }
                        const line = await read(secret.label);
                        if (line === null) {
                            return null;
                        }
                        const value = line.trim();
                        const problem = !value ? 'Nothing was pasted.' : secret.problem === null ? null : secret.problem(value);
                        if (problem) {
                            return {
                                problem
                            };
                        }
                        _log.bootstrap('');
                        _log.bootstrap(`  ${(0, _picocolors.dim)(`Registering ${secret.name}...`)}`);
                        return {
                            failure: register({
                                name: secret.name,
                                value
                            })
                        };
                    }
                });
                if (outcome === null) {
                    choice = null;
                    break;
                }
                if ('failure' in outcome) {
                    _log.bootstrap(outcome.failure === null ? `  ${(0, _picocolors.green)('✓')} Registered ${secret.name} in ${repo}` : `  Could not register ${secret.name} in ${repo}. ${outcome.failure}`);
                    // A failed replacement may have left a secret the user rejected, so
                    // it stays a step left.
                    registered = outcome.failure === null;
                    break;
                }
                choice = await (0, _chooseoption.chooseOption)({
                    question: outcome.problem,
                    values: {
                        again: 'Paste again',
                        later
                    },
                    defaultValue: 0,
                    firstPrompt: true
                });
            }
            stopped = choice === null || choice === undefined;
        }
        results.push({
            secret,
            registered
        });
    }
    return results;
}
function remainingSteps({ results, repo, url }) {
    const done = results.filter((result)=>result.registered);
    const left = results.filter((result)=>!result.registered);
    const count = left.length + 1;
    const lines = [
        '',
        `  ${(0, _picocolors.bold)(count === 1 ? 'One step left' : `Finish setup in ${count} steps`)}`,
        '',
        ...done.map(({ secret })=>`  ${(0, _picocolors.green)('✓')} ${secret.name} registered`),
        ...done.length ? [
            ''
        ] : []
    ];
    left.forEach(({ secret }, index)=>{
        lines.push(`  ${(0, _picocolors.bold)(`${index + 1}. Add ${secret.name}`)}`, ...secret.description.map((line)=>`     ${line}`), '', `     ${(0, _picocolors.dim)('Create one:')} ${secret.createUrl}`, ...secret.createSteps.map((line)=>`     ${line}`), // The host keeps the command on GitHub.com when the GitHub CLI defaults
        // to another host.
        `     ${(0, _picocolors.cyan)(`gh secret set ${secret.name} --repo github.com/${repo}`)}`, '');
    });
    lines.push(`  ${(0, _picocolors.bold)(count === 1 ? 'Merge the setup pull request' : `${count}. Merge the setup pull request`)}`, `     ${(0, _picocolors.cyan)(url)}`, '', '     Review and merge it. Upgrades then run every day.', `     ${(0, _picocolors.dim)('Run one now:')} Actions > Next.js upgrade > Run workflow`, '');
    return lines.join('\n');
}

//# sourceMappingURL=setup-secrets.js.map