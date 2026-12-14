# Changelog

## v0.8.0-beta.2

SERPsmith now gives you clearer feedback when an article stops and more time to verify a deployment before asking you to investigate.

- Get rejection alerts that distinguish unpublished drafts from uncertain publication outcomes. Repeated alerts for the same job, reason and publication state are suppressed.
- Give a draft one correction for supported link and plain-text formatting errors, then check it again before generating artwork. Writing guidance favors short, descriptive link text.
- Enable tracking-only writing and review per blog. A blocked, unavailable or inconclusive review stops publication. Changes to reviewed copy or policy require a fresh verdict.
- Alternate illustration and photography requests per blog, using the last published article rather than rotating on failed attempts.
- Verify configured inline summary notices, article links and breadcrumb variants more accurately, including pages with embedded Next.js resources.
- Allow up to five minutes for deployment verification and keep a concise diagnostic when the wait expires. Improve private-copy checks and Git availability checks on macOS.

This beta still requires a compatible site integration, authenticated tools and configured services. Editorial review is not a guarantee of factual accuracy, and successful search submissions do not guarantee indexing.

## v0.8.0-beta.1

A rebuilt SERPsmith application for researched blog publishing.

- A shared durable workflow for independent manual requests and per-blog calendars.
- Source-grounded research, drafting and fact-checking, with verified product claims and contextual links.
- Lead-first articles, TL;DR summaries, five FAQ pairs and matching structured data; optional category and breadcrumb integration.
- Editorial artwork with bounded fallback routes, durable spending records and explicit image-only authorizations.
- Git-based publication, public-page verification and recovery that preserves accepted and uncertain effects.
- Search submissions, completion messages, selective follow-ups and consolidated review reminders.
- Cleanup of full working articles and artwork after verified publication, while retaining compact operational metadata.

### Beta requirements and limitations

- Configure a compatible Hermes installation, external accounts and a supported website integration before publishing.
- Dedicated image API authentication currently requires macOS Keychain. Subscription fallback requires compatible authenticated Hermes capabilities.
- Supported PHP and Next.js layouts require integration; installation does not convert arbitrary websites, install category pages or start a background service.
- Search-submission acceptance is not indexing confirmation. Local checks do not establish live provider availability or unattended-operation reliability.
- Review [setup and usage](README.md) and [operating instructions](SKILL.md) before execution. Installing this version does not migrate or activate an existing installation automatically.
