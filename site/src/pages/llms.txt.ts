// llms.txt in the llmstxt.org format: an H1, one blockquote summary, then sections of links.
// The Markdown copies it links to are written from the built HTML (scripts/markdown.mjs).
import type { APIRoute } from 'astro';
import { abs, claudeSetupUrl, description, item17, labUrl, repoUrl, releaseUrl, trailcam, version, updated, license, installLine, privacy } from '../lib/project';

export const GET: APIRoute = () => {
  const optional = [
    `- [Changelog](${repoUrl}/blob/main/CHANGELOG.md): every change, newest first`,
    `- [Licence](${license.url}): ${license.name}`,
    `- [Essence ${version} release](${releaseUrl}): release notes and assets`,
    `- [Releases feed](${abs('/feed.xml')}): RSS, one item per released version`,
  ];
  if (privacy.mode === 'live') optional.unshift(`- [Privacy](${abs('/privacy/index.md')}): what this site collects`);
  const body = `# Essence

> ${description} Version ${version}, ${license.name}, last updated ${updated}.

For Claude Code, install the hooks from the repository: \`${installLine}\`. For a compatible Trailcam installation, use the separate optional Essence companion and manage memory with \`/essence\`. This path does not require Claude Code or its hooks.

## Docs

- [Essence, the whole page as Markdown](${abs('/index.md')}): what it is, how a session starts, synthesis, the studio, the sketchbook, limits
- [README](${repoUrl}/blob/main/README.md): the reference, with install and settings
- [Claude Code hook setup](${claudeSetupUrl}): installation, checks and undo
- [AGENTS.md](${repoUrl}/blob/main/AGENTS.md): instructions for coding agents working in the repository

## Source

- [Repository](${repoUrl}): native companion, hooks, templates, examples, tests and this website

## Related projects

- [Trailcam](${trailcam.url}) ([source](${trailcam.source})): terminal coding agent that can use the optional Essence companion
- [Item 17](${item17.url}) ([source](${item17.source})): separate job identity and credential framework; not required by Essence
- [The SiC Lab](${labUrl}): home of all three projects

## Optional

${optional.join('\n')}
`;
  return new Response(body, { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
};
