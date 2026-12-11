import { Component, DestroyRef, EventEmitter, Input, OnChanges, Output, inject, signal } from '@angular/core';
import { HttpClient, HttpErrorResponse } from '@angular/common/http';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import type { Site } from './panel';
import { PREVIEW_MODE } from './preview-mode';

interface MailList { enabled:boolean; url:string|null; boxes:{address:string;state:'ready'|'pending'}[] }
@Component({selector:'odb-webmail',templateUrl:'./webmail.html',styles:`label{display:grid;gap:.35rem;margin:.8rem 0}input:disabled{border-style:dashed;opacity:.75;cursor:not-allowed}select{color:var(--text);background:var(--input);border:1px solid var(--line);padding:.6rem;border-radius:.4rem}ul{padding-left:1.2rem}li{overflow-wrap:anywhere}form{max-width:35rem}`})
export class Webmail implements OnChanges {
  @Input({required:true}) sites:Site[]=[];
  @Output() expired=new EventEmitter<HttpErrorResponse>();
  readonly preview=inject(PREVIEW_MODE); private http=inject(HttpClient); private destroy=inject(DestroyRef);
  readonly id=signal(''); readonly data=signal<MailList|null>(null); readonly busy=signal(false); readonly message=signal('');
  private revision=0;
  get live(){ return this.sites.filter(s=>s.live); }
  get domain(){ return this.live.find(s=>s.id===this.id())?.name; }
  ngOnChanges(){
    const id=this.live.some(s=>s.id===this.id())?this.id():this.live[0]?.id??'';
    if(id!==this.id() || (id && !this.busy() && !this.data()))this.select(id);
  }
  private post<T>(op:string,args:Record<string,string>){
    return this.http.post<T>('/api/panel',{op,args},{headers:{'X-ODB-Panel':'1'}}).pipe(takeUntilDestroyed(this.destroy));
  }
  private failed(e:HttpErrorResponse,rev:number){
    if(rev!==this.revision)return; this.busy.set(false);
    if(e.status===401 || (e.status===403 && e.error?.error==='sign in again')){this.data.set(null); this.expired.emit(e);return;}
    this.message.set((typeof e.error?.error==='string'?e.error.error:'Mail service unavailable')+'. Refresh the mailbox list before retrying.');
  }
  select(id:string,notice=''){
    const rev=++this.revision; this.id.set(id); this.data.set(null); this.message.set(notice); this.busy.set(!!id);
    if(!id)return;
    this.post<MailList>('mail-list',{id}).subscribe({next:r=>{if(rev===this.revision){this.data.set(r);this.busy.set(false);}},error:e=>this.failed(e,rev)});
  }
  create(local:string,pw:HTMLInputElement){
    if(this.busy()||!this.data()?.enabled||!this.domain)return;
    const id=this.id(),rev=++this.revision; const password=this.preview?'':pw.value; pw.value=''; this.busy.set(true);this.message.set('Preparing mailbox and verifying DNS…');
    this.post<{ok:boolean}>('mail-create',{id,local,password}).subscribe({next:()=>{if(rev===this.revision)this.select(id,'Mailbox provisioning completed.');},error:e=>this.failed(e,rev)});
  }
}
