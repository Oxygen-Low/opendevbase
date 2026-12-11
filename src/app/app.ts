import { Component, inject } from '@angular/core';
import { ApiService } from './api.service';
import { Panel } from './panel';

@Component({
  imports: [Panel],
  selector: 'app-root',
  styleUrl: './app.css',
  templateUrl: './app.html',
})
export class App {
  private readonly api = inject(ApiService);

  readonly health = this.api.health;

  constructor() {
    this.api.refresh();
  }

  refresh(): void {
    this.api.refresh();
  }
}
