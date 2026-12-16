# meta/: how Outreel is designed and why

Everything that is not code: what we are building, for whom, the requirements, the architecture, the design rules, and every decision that shaped them.

| Folder | Contents |
|---|---|
| [01-product/](01-product/) | [Vision](01-product/vision.md) · [Users & market](01-product/users-and-market.md) · [Requirements](01-product/requirements.md) · [Roadmap](01-product/roadmap.md) |
| [02-architecture/](02-architecture/) | [Software Architecture Document (SAD)](02-architecture/sad.md) · [LLM gateway](02-architecture/llm-gateway.md) · [Studio pipeline](02-architecture/studio-pipeline.md) · [Agent pipeline](02-architecture/agent-pipeline.md) |
| [03-design/](03-design/) | [Video style guide](03-design/video-style-guide.md) · [Prompt design](03-design/prompt-design.md) · [CLI conventions](03-design/cli.md) |
| [adr/](adr/) | Architecture Decision Records, one file per decision ([index](adr/README.md)); the current stack is set by [ADR-0008](adr/0008-pydantic-ai-gateway.md) (Pydantic AI gateway) and [ADR-0009](adr/0009-engineering-standards-and-tech-stack.md) (engineering standards and tech stack) |

## How to use these documents

- **Before a feature:** check it against [requirements](01-product/requirements.md) and the [roadmap](01-product/roadmap.md). Add a requirement ID if it is new.
- **Before merging any change:** it must pass the [engineering requirements](01-product/requirements.md#engineering-requirements) (NFR-10…19: lint, format, strict types, coverage, hermetic tests, CI, locked dependencies, secrets hygiene, docs, changelog). The commands are in [CONTRIBUTING.md](../CONTRIBUTING.md).
- **When you make a decision that is hard to reverse** (a dependency, a data format, a provider, a policy): write an ADR from [the template](adr/0000-template.md). Never edit an accepted ADR's decision; supersede it with a new one.
- **When the code and a document disagree:** the code is the truth; fix the document in the same pull request.
