import { Component, input, output, signal } from '@angular/core';
import type { Snapshot } from './panel';
import type { WorkspacePage } from './workspace-pages';

@Component({
  selector: 'odb-sidebar', styleUrl: './sidebar.css',
  template: `
    <div class="rail" [class.open]="expanded()">
      <div class="brand-row"><a class="brand" [attr.href]="prefix() + '#/overview'" (click)="expanded.set(false)">
        <svg aria-hidden="true" width="30" height="32" viewBox="0 0 30 32"><path fill="currentColor" d="M15 1 28 8.5 15 16 2 8.5zM2 13l13 7.5L28 13v4L15 24.5 2 17zM2 21l13 7.5L28 21v3.5L15 32 2 24.5z"/></svg>
        <span>OpenDevBase<small>Hosting console</small></span></a>
        <button class="menu" type="button" aria-controls="sidebar-body" [attr.aria-expanded]="expanded()" (click)="expanded.set(!expanded())">{{ expanded() ? 'Close menu' : 'Menu' }}</button>
      </div>
      <div class="rail-body" id="sidebar-body">
        <nav aria-label="Workspace navigation">
          @for (group of groups; track group.label) {
            @if (!group.admin || account().role === 'admin') {
              <p class="section-label">{{ group.label }}</p>
              @for (item of pages(); track item.id) { @if (item.admin === group.admin) {
                <a class="nav-link" [attr.href]="prefix() + '#/' + item.id" [attr.aria-current]="current() === item.id ? 'page' : null" (click)="expanded.set(false)">
                  <svg width="17" height="17" viewBox="0 0 24 24" aria-hidden="true"><path [attr.d]="item.icon"/></svg>{{ item.label }}
                </a>
              } }
            }
          }
        </nav>
        <footer><span class="avatar" aria-hidden="true">{{ account().actor.slice(0,1).toUpperCase() }}</span>
          <span class="identity"><strong>{{ account().actor }}</strong><small>{{ account().role === 'admin' ? 'Administrator' : 'Tenant' }}</small></span>
          @if (!preview()) { <button class="signout" type="button" aria-label="Sign out" title="Sign out" [disabled]="busy()" (click)="logout.emit()">↪</button> }
        </footer>
      </div>
    </div>
  `,
})
export class Sidebar {
  readonly account = input.required<Snapshot>();
  readonly pages = input.required<readonly WorkspacePage[]>();
  readonly current = input.required<string>();
  readonly prefix = input('');
  readonly busy = input(false);
  readonly preview = input(false);
  readonly logout = output<void>();
  readonly expanded = signal(false);
  readonly groups = [{ label: 'Workspace', admin: false }, { label: 'Administration', admin: true }];
}
