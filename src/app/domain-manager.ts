import { Component, inject, input, model, output, signal } from '@angular/core';
import type { Site, Snapshot } from './panel';
import { PREVIEW_MODE } from './preview-mode';
import { GROUPS, toolHref } from './domain-tools';

export interface AddRequest { name: string; form: HTMLFormElement }

@Component({ selector: 'odb-domain-manager', templateUrl: './domain-manager.html', styleUrl: './domain-manager.css' })
export class DomainManager {
  readonly account = input.required<Snapshot>();
  readonly search = input('');
  readonly preview = inject(PREVIEW_MODE);
  readonly groups = GROUPS;
  readonly toolHref = toolHref;
  readonly register = output<AddRequest>();
  readonly adding = signal(false);
  readonly expandedIds = model.required<ReadonlySet<string>>();

  toggleSite(site: Site) {
    const next = new Set(this.expandedIds());
    if (next.has(site.id)) next.delete(site.id);
    else next.add(site.id);
    this.expandedIds.set(next);
  }
  add(name: string, form: HTMLFormElement) { this.register.emit({ name: name.trim().toLowerCase(), form }); }
}
