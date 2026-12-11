import { HttpErrorResponse } from '@angular/common/http';
import { Component, computed, inject, input, output } from '@angular/core';
import { DeployRequest, GitDeploy } from './git-deploy';
import { DnsRecords } from './dns-records';
import { HttpsCert } from './https-cert';
import type { Site, Snapshot } from './panel';
import { PREVIEW_MODE } from './preview-mode';
import { ToolRoute, TOOLS, toolHref } from './domain-tools';

@Component({
  selector: 'odb-domain-tool-page', imports: [GitDeploy, DnsRecords, HttpsCert], templateUrl: './domain-tool-page.html',
  styles: `
    :host { display:block; }
    .tool-nav { display:flex; flex-wrap:wrap; gap:.35rem; border-bottom:1px solid var(--line); margin-bottom:1.2rem; padding-bottom:.5rem; }
    .tool-nav a { color:var(--secondary); border:1px solid transparent; border-radius:.4rem; padding:.35rem .7rem; font-size:.9rem; text-decoration:none; }
    .tool-nav a:hover, .tool-nav a[aria-current=page] { color:var(--mint); background:var(--green-bg); border-color:#40574a; }
    .nameservers { padding-left:1.55rem; } dl { display:grid; grid-template-columns:auto 1fr; gap:.5rem 1rem; font-size:.9rem; } dt {color:var(--muted)} dd {margin:0; min-width:0;}
  `,
})
export class DomainToolPage {
  readonly account = input.required<Snapshot>();
  readonly route = input.required<ToolRoute>();
  readonly search = input('');
  readonly preview = inject(PREVIEW_MODE);
  readonly tools = TOOLS;
  readonly toolHref = toolHref;
  readonly verify = output<Site>();
  readonly publish = output<DeployRequest>();
  readonly expired = output<HttpErrorResponse>();
  readonly directory = computed(() => {
    const owner = this.account(), site = this.route().site;
    const root = owner.role === 'admin' ? `/srv/opendevbase/users/${owner.actor}` : '/sites';
    return `${root}/${site.name}${site.release ? '/' + site.release : ''}`;
  });
}
