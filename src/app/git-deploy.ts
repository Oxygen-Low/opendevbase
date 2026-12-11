import { Component, inject, input, output } from '@angular/core';
import type { Site } from './panel';
import { PREVIEW_MODE } from './preview-mode';

export interface DeployRequest { site: Site; repo: string; form: HTMLFormElement }

@Component({
  selector: 'odb-git-deploy',
  template: `
    <form #form (submit)="$event.preventDefault(); submitRepo.emit({site: site(), repo: repo.value, form})">
      <label>Public GitHub HTTPS URL
        <input #repo type="url" name="repo" [value]="preview ? 'https://github.com/example/node-site' : ''" required maxlength="250" autocapitalize="none" spellcheck="false">
      </label>
      <button class="primary">Deploy from Git</button>
    </form>
    @if (site().release) { <p>Published: @if (preview) { <code>https://{{ site().name }}</code> } @else { <a [href]="'https://' + site().name">https://{{ site().name }}</a> }</p> }
  `,
  styles: `:host {display:block} form {max-width:42rem} label {display:grid;gap:.35rem;margin:.85rem 0;font-size:.9rem;font-weight:550} p {margin-bottom:0}`,
})
export class GitDeploy {
  readonly site = input.required<Site>();
  readonly preview = inject(PREVIEW_MODE);
  readonly submitRepo = output<DeployRequest>();
}
