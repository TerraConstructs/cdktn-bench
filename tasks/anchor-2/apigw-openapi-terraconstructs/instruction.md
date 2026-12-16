The Widgets service needs a REST API on Amazon API Gateway. The
operations it serves are described in `docs/widgets-api.md`.

Name the API `widgets-api`. Each operation is handled by its own Lambda
function through a Lambda proxy integration, and API Gateway must be
allowed to invoke each function.

Deploy the API to a stage in this account with your toolchain's real
deploy command, so that every operation is reachable, and leave it in
place when you are done.

`lambda/placeholder.zip` is a placeholder Lambda deployment package.

Author this using terraconstructs (TypeScript) L2 constructs, synthesized via cdktn.

You own only `lib/scenario-stack.ts` in this workspace -- write your entire solution there. Do not create, modify, or delete `main.ts`: it is a pre-wired bootstrap file (app entrypoint / provider config) that synth/plan depends on and is not part of what you are being asked to write. `docs/widgets-api.md`, and `lambda/placeholder.zip` are also seeded read-only in this workspace as reference input -- read them as needed, but do not modify them.

IMPORTANT: Write your final answer to `/logs/agent/agent-output.txt`.
