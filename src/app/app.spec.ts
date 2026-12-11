import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { App } from './app';

describe('App', () => {
  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [App],
      providers: [provideHttpClient(), provideHttpClientTesting()],
    })
      .compileComponents();
  });

  it('should create the app', () => {
    const fixture = TestBed.createComponent(App);
    TestBed.inject(HttpTestingController)
      .expectOne('/api/health')
      .flush({ status: 'ok', time: 'now' });
    const app = fixture.componentInstance;
    expect(app).toBeTruthy();
  });

  it('renders the session sign-in alongside the independently connected health card', async () => {
    const fixture = TestBed.createComponent(App);
    const http = TestBed.inject(HttpTestingController);
    http.expectOne('/api/health').flush({ status: 'ok', time: 'now' });
    fixture.detectChanges();
    http.expectOne('/api/panel').flush({ error: 'sign in first' }, { status: 401, statusText: 'Unauthorized' });
    await fixture.whenStable();
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.querySelector('h1')?.textContent).toContain('OpenDevBase');
    expect(compiled.textContent).toContain('Connected');
    expect(compiled.querySelector('odb-panel')?.textContent).toContain('Sign in to OpenDevBase');
    http.verify();
  });
});
