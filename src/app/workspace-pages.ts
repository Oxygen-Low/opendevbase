export const PAGES = [
  { id: 'overview', label: 'Overview', description: 'A snapshot of your hosting workspace.', admin: false, icon: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z' },
  { id: 'domains', label: 'Domains', description: 'Expand a website to manage its DNS, files, deployments, and runtime.', admin: false, icon: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z M3 12h18 M12 3c5 5 5 13 0 18-5-5-5-13 0-18z' },
  { id: 'webmail', label: 'Webmail', description: 'Create mailboxes for your domains and open Roundcube.', admin: false, icon: 'M3 5h18v14H3z M3 6l9 7 9-7' },
  { id: 'accounts', label: 'Accounts', description: 'Create managed accounts and control who can administer this host.', admin: true, icon: 'M15 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0z M3 21v-2a6 6 0 0 1 6-6h4a6 6 0 0 1 6 6v2 M17 4a4 4 0 0 1 0 8 M21 15a4 4 0 0 1 2 4' },
  { id: 'host-access', label: 'Host access', description: 'Connect to the Ubuntu host with your administrator identity.', admin: true, icon: 'M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1z M7 9l3 3-3 3m6 0h4' },
] as const;
export type WorkspacePage = typeof PAGES[number];
