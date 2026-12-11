import type { Site } from './panel';

export const GROUPS = [
  { label: 'Hosting & DNS', tools: [
    { id: 'dns', label: 'DNS settings', hint: 'Nameservers & delegation', path: 'M2 12h20M12 2a10 10 0 1 1 0 20 10 10 0 0 1 0-20Zm0 0c5 5 5 15 0 20-5-5-5-15 0-20Z' },
    { id: 'tls', label: 'HTTPS', hint: 'Let’s Encrypt certificate', path: 'M7 11V8a5 5 0 0 1 10 0v3M5 11h14v10H5zM12 15v3' },
    { id: 'files', label: 'Files', hint: 'Release folder & access', path: 'M3 7V5a1 1 0 0 1 1-1h5l2 3h9a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V7Zm0 3h18' },
  ] },
  { label: 'Development', tools: [
    { id: 'git', label: 'Git deployment', hint: 'Publish from a repository', path: 'M7 7v10m0-4c6 0 10-1 10-6M9.5 5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0Zm0 14a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0Zm10-14a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0Z' },
    { id: 'node', label: 'Node.js', hint: 'Runtime & startup command', path: 'm12 2 9 5v10l-9 5-9-5V7z M8.5 15V9l7 6V9' },
  ] },
] as const;

export type DomainTool = typeof GROUPS[number]['tools'][number];
export const TOOLS = GROUPS.reduce<DomainTool[]>((items, group) => [...items, ...group.tools], []);
export interface ToolRoute { site: Site; tool: DomainTool }

export function toolHref(domain: string, tool: DomainTool['id'], search = '') {
  return `/domain/${encodeURIComponent(domain)}/${tool}${search}`;
}

// undefined: workspace page; null: missing domain/tool. Never use a URL name as an API id.
export function resolveTool(path: string, sites: Site[]): ToolRoute | null | undefined {
  if (path !== '/domain' && !path.startsWith('/domain/')) return undefined;
  const parts = /^\/domain\/([^/]+)\/([^/]+)\/?$/.exec(path);
  if (!parts) return null;
  let name: string;
  try { name = decodeURIComponent(parts[1]); } catch { return null; }
  const site = sites.find(s => s.name === name);
  const tool = TOOLS.find(t => t.id === parts[2]);
  return site && tool ? { site, tool } : null;
}
