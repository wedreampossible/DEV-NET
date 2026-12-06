'use strict';
'require baseclass';
'require rpc';
function method(name,params){return rpc.declare({object:'devnet.files',method:name,params,expect:{'':{}}})}
const list=method('browse',['library','folder','skip']), state=method('state',[]), make=method('create',['library','folder','mode','days','remote']);
const moveFile=method('move',['library','folder','name','destination']);
const edit=method('update',['id','mode','enabled','remote']), revoke=method('revoke',['id']), link=method('link',['id']), historySwitch=method('history',['enabled']);
function element(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n}
function button(label,fn){const b=element('button',label);b.type='button';b.onclick=fn;return b}
async function value(p){const r=await p;if(!r.ok)throw Error(r.error||'Action unavailable. Sign in again.');return r.value}
function size(n){if(n<1024)return n+' B';let i=0;while(n>=1024&&i<4){n/=1024;i++}return n.toFixed(1)+' '+['B','KiB','MiB','GiB','TiB'][i]}
function mount(host,network){
    const get=id=>host.querySelector('#sw-'+id), files=get('files'), net=get('network'), msg=get('file-status');
    let lib='WILKO',folder='',next=-1,version=0,loaded=false,data=null,ready=false,changing=false;
    const say=m=>{msg.textContent=m};
    const run=fn=>async()=>{try{await fn()}catch(e){say(e.message||'Request failed.')}};
    const copy=async(text)=>{if(navigator.clipboard){await navigator.clipboard.writeText(text);say('Link copied.')}else window.prompt('Copy this link',text)};
    function hash(l,f){return '#files?'+new URLSearchParams({library:l,folder:f})}
    function route(l,f){location.hash=hash(l,f)}
    function linkURL(p,remote){const url=new URL(remote?data.endpoints.Public:data.endpoints.Local);url.searchParams.set('id',p.id);url.hash=p.secret;return url.href}
    async function give(id,remote){const p=await value(link(id));const url=linkURL(p,remote);
        if(navigator.share){try{await navigator.share({title:p.folder||p.library,url});return}catch(e){if(e.name==='AbortError')return}}
        await copy(url)
    }
    async function showQR(id,remote){
        const [p,encoder]=await Promise.all([value(link(id)),L.require('wilko.qr')]);
        const addr=linkURL(p,remote),code=encoder.encode(addr),count=code.getModuleCount(),scale=5;
        const dialog=element('dialog'),canvas=element('canvas');canvas.width=canvas.height=(count+8)*scale;canvas.style.maxWidth='min(75vw,300px)';canvas.style.height='auto';
        const ctx=canvas.getContext('2d');ctx.fillStyle='#fff';ctx.fillRect(0,0,canvas.width,canvas.height);ctx.fillStyle='#102320';
        for(let y=0;y<count;y++)for(let x=0;x<count;x++)if(code.isDark(y,x))ctx.fillRect((x+4)*scale,(y+4)*scale,scale,scale);
        dialog.append(element('h3',p.folder||p.library),element('p',remote?'Scan from anywhere':'Join the router Wi-Fi, then scan'),canvas,element('p',p.mode==='write'?'Read & write':'Read only'),button('Copy link',run(()=>copy(addr))),button('Close',()=>dialog.close()));
        host.append(dialog);dialog.addEventListener('close',()=>dialog.remove(),{once:true});dialog.showModal()
    }
    async function refreshState(){data=await value(state());const rows=get('passes');rows.replaceChildren();get('public-state').textContent=data.internetReady?'Internet links available':'Internet link service offline';
        get('history-toggle').checked=data.history;get('history-state').textContent=data.historyTask|| (data.history?'Recording':'Paused · saved history retained');
        get('history-toggle').disabled=data.historyTask==='Saving'||!L.hasViewPermission();
        get('owner-local').value=data.endpoints.LocalAdmin;get('owner-remote').value=data.endpoints.Admin;
        if(!data.passes.length){rows.append(element('p','No active folder links.','sw-secondary'));return}
        for(const p of data.passes){const card=element('article',null,'sw-pass');
            card.append(element('strong',p.library+(p.folder?' / '+p.folder:'')),element('small',(p.enabled?'Enabled':'Paused')+' · '+(p.remote?'Internet and Wi-Fi':'Router Wi-Fi')+' · Expires '+new Date(p.until*1000).toLocaleDateString()));
            const actions=element('div',null,'sw-media-actions');
            const update=async(mode,en,remote)=>{await value(edit(p.id,mode,en,remote));await refreshState()};
            const perm=element('select');perm.setAttribute('aria-label','Permission for '+(p.folder||p.library));
            for(const [v,t] of [['read','Read only'],['write','Read & write']]){const o=element('option',t);o.value=v;perm.append(o)}perm.value=p.mode;perm.disabled=p.library==='Apps';perm.onchange=run(()=>update(perm.value,p.enabled,p.remote));actions.append(perm);
            actions.append(button(p.enabled?'Turn off':'Turn on',run(()=>update(p.mode,!p.enabled,p.remote))));
            const wifi=button('Share Wi-Fi link',run(()=>give(p.id,false)));wifi.disabled=!p.enabled;actions.append(wifi);const qr=button('Wi-Fi QR',run(()=>showQR(p.id,false)));qr.disabled=!p.enabled;actions.append(qr);
            if(p.remote){const away=button('Share internet link',run(()=>give(p.id,true)));away.disabled=!p.enabled;actions.append(away);const qr=button('Internet QR',run(()=>showQR(p.id,true)));qr.disabled=!p.enabled;actions.append(qr)}
            actions.append(button(p.remote?'Disable internet':'Enable internet',run(()=>update(p.mode,p.enabled,!p.remote))));
            actions.append(button('Revoke',run(async()=>{if(confirm('Permanently revoke this folder link?')){await value(revoke(p.id));await refreshState()}})));
            card.append(actions);rows.append(card)
        }
    }
    function ownerDownload(n){const f=element('form');f.method='POST';f.action=L.env.cgi_base+'/cgi-download';f.target='_blank';f.rel='noopener';
        const base=lib==='Apps'?'/mnt/nas/DEV-NET-Apps':lib==='WILKO'?'/tmp/wilko-smb-export':'/tmp/wilko-studio-export';
        for(const [k,v] of Object.entries({sessionid:L.env.sessionid,path:base+'/'+(folder?folder+'/':'')+n,filename:n,mimetype:'application/octet-stream'})){const field=element('input');field.type='hidden';field.name=k;field.value=v;f.append(field)}
        document.body.append(f);f.submit();f.remove()
    }
    let pendingMove=null,moving=false;
    function showMove(){
        if(pendingMove&&lib!==pendingMove.library)pendingMove=null;
        get('moving').hidden=!pendingMove;
        if(!pendingMove)return;
        get('move-label').textContent='Moving '+pendingMove.name+' · Open the destination folder.';
        get('move-here').disabled=moving||!ready||folder===pendingMove.folder;
    }
    get('move-cancel').onclick=()=>{pendingMove=null;showMove()};
    get('move-here').onclick=run(async()=>{
        const m=pendingMove,target=folder;
        if(!m||!ready||moving||m.folder===target||m.library!==lib)return;
        moving=true;showMove();
        try{
            await value(moveFile(m.library,m.folder,m.name,target));pendingMove=null;
            await browse();say('Moved '+m.name+' to '+(target||lib)+'.');
        }finally{moving=false;showMove()}
    });
    async function browse(offset=0){const v=++version;if(!offset){ready=false;showMove();get('file-rows').replaceChildren();get('issue-link').disabled=true}
        say('Opening folder…');const result=await value(list(lib,folder,offset));if(v!==version)return;
        const mode=get('pass-mode');mode.disabled=lib==='Apps';if(mode.disabled)mode.value='read';
        ready=true;showMove();get('library').value=lib;get('folder-name').textContent=folder||lib;get('up-folder').disabled=!folder;get('issue-link').disabled=!L.hasViewPermission();
        for(const item of result.items){const row=button('',()=>item.dir?route(lib,(folder?folder+'/':'')+item.name):ownerDownload(item.name));row.className='sw-file-row';
            row.append(element('strong',item.name),element('small',item.dir?'Folder ›':size(item.size)+' ↓'));const entry=element('div',null,'sw-file-entry');entry.append(row);
            if(!item.dir&&lib!=='Apps'&&L.hasViewPermission())entry.append(button('Move',()=>{
                pendingMove={library:lib,folder,name:item.name};showMove();get('moving').scrollIntoView({block:'nearest'});get('move-cancel').focus()
            }));
            get('file-rows').append(entry)}
        next=result.next;get('file-more').hidden=next<0;say(!offset&&!result.items.length?'This folder is empty.':'')
    }
    get('library').onchange=e=>route(e.target.value,'');get('up-folder').onclick=()=>route(lib,folder.split('/').slice(0,-1).join('/'));
    get('file-more').onclick=run(()=>browse(next));get('issue-link').onclick=run(async()=>{
        if(!ready||changing)return;changing=true;get('issue-link').disabled=true;
        try{await value(make(lib,folder,get('pass-mode').value,Number(get('pass-days').value),get('pass-scope').value==='internet'));await refreshState();say('Link created for '+(folder||lib)+'.');get('passes').scrollIntoView({block:'nearest'})}
        finally{changing=false;get('issue-link').disabled=!ready||!L.hasViewPermission()}
    });
    for(const [id,field] of [['copy-local','owner-local'],['copy-remote','owner-remote']])get(id).onclick=run(()=>copy(get(field).value));
    get('history-toggle').onchange=run(async()=>{
        const enabled=get('history-toggle').checked;get('history-toggle').disabled=true;
        try{await value(historySwitch(enabled));for(let i=0;i<30;i++){await new Promise(r=>setTimeout(r,1700));await refreshState();if(data.history===enabled&&!data.historyTask)return;if(data.historyTask&&data.historyTask!=='Saving')throw Error(data.historyTask)}throw Error('Check history status again in a moment.')}
        finally{await refreshState()}
    });
    async function navigate(){const isNetwork=location.hash==='#network';
        files.hidden=isNetwork;net.hidden=!isNetwork;for(const [id,selected] of [['tab-files',!isNetwork],['tab-network',isNetwork]])get(id).setAttribute('aria-current',selected?'page':'false');
        if(isNetwork){if(!loaded){loaded=true;network()}return}
        const args=new URLSearchParams(location.hash.split('?')[1]||'');lib=['Apps','STUDIO'].includes(args.get('library'))?args.get('library'):'WILKO';folder=args.get('folder')||'';
        await Promise.all([browse(),refreshState()])
    }
    window.addEventListener('hashchange',run(navigate));run(navigate)()
}
return baseclass.extend({mount});
