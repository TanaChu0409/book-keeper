# BookKeeper repository guidance

BookKeeper is a .NET 8 Minimal API for personal finance. Preserve its Vertical Slice Architecture, MediatR CQRS, EF Core and PostgreSQL. Application source is in `BookKeeper/BookKeeper/BookKeeper.Api`.

## Before changing code

- Read the relevant feature, the API contract and its tests. Start with [README.md](README.md) for navigation.
- Refer to [BookKeeper project memory](my-ai-swarm/project-memory.md) for architectural decisions and the [workflow routes](my-ai-swarm/procedures/WORKFLOW_ROUTES.md) for optional role-based handoffs. Use current code and tests to verify implementation details.
- Work on a feature branch and open a PR. Do not push directly to protected `main`, change protection, or merge without the maintainer's explicit authorization.

## Implementation

- Keep Endpoints focused on HTTP binding and response mapping; send Commands or Queries via MediatR. Keep persistence in handlers or the existing data layer.
- Follow the feature's FluentValidation and Result patterns. Preserve ownership checks, date boundaries and documented money semantics.
- Keep changes scoped. Call out schema, security, dependency or API contract changes in the PR. Never run migrations or tests against production data.

## Verification

- Run `./harness/verify.sh quick` for restore, Release build and fast tests.
- Run `./harness/verify.sh smoke` after `quick` for changes to API flows, persistence, migrations or the harness. Use a disposable PostgreSQL database; see [setup and CI details](harness/README.md).
- Keep CI checks and security auditing enabled. Report which checks ran, any failures or skips, and residual risks in the PR.
