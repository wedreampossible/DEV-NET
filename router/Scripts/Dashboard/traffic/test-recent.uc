// Append to recent.uc's pure collection functions before uloop.init().
function check(ok, reason) { if (!ok) die(reason); }
function flow(rx,tx,ended,port) { return ['192.0.2.2','203.0.113.1',port || 40000,443,'tcp','usb',rx,tx,ended]; }
function feed(t, flows, shared, truncated) {
    consume({accounting:true, partial:!!truncated, flows:flows, boot:'fixture', seconds:t,
        dnsAvailable:true, names:shared==null?{}:{'203.0.113.1':{names:shared,shared:length(shared)>1}},
        devices:{'192.0.2.2':{name:'Test laptop',mac:join(':',['00','00','00','00','00','01'])}}},1700000000+t);
}
feed(0,[flow(1024,100,false)],['first.example']);
feed(4,[flow(4096,150,false)],['other.example']);
check(length(records)==0,'moving flow incorrectly shown');
feed(8,[],null,true);
check(length(records)==0,'partial scan counted as a completion');
feed(25,[flow(4096,175,false)],null);
check(length(records)==1 && records[0].status=='idle' && records[0].device=='Test laptop','idle detection and identity');
check(records[0].dns.shared && length(records[0].dns.names)==2,'historical ambiguous DNS');
let id=records[0].id;
feed(29,[flow(5000,185,false)],null);
check(!length(records),'resumed transfer should leave recent list');
feed(33,[flow(8000,300,true)],null);
feed(37,[flow(8000,330,true)],null);
feed(41,[],null);
check(length(records)==1 && records[0].id==id && records[0].status=='closed','finalization must be idempotent');
check(records[0].rx==8000 && records[0].tx==330 && records[0].stamp==1700000033,'final counters and last receive');
feed(45,[flow(400,100,true)],null);
feed(49,[flow(700,120,false)],null);
feed(53,[],null);
check(length(records)==3 && records[0].rx==700 && records[0].status=='last-seen','tuple reuse and disappearance');
feed(57,[flow(350,4000,true)],null);
check(length(records)==3,'upload-dominated connection included');
for(let i=0;i<60;i++) feed(61+i,[flow(8000,300,true,40100+i)],null);
check(length(records)==keep && records[0].sport==40159,'ring limit and newest-first ordering');
consume({accounting:false},1700000130);
check(!healthy && length(records)==keep,'failed sample cleared history');
feed(86400+125,[],null);
check(!length(records),'expired history retained');
print('PASS closed, idle, resumed, partial, DNS ambiguity, stable identity, bytes, tuple reuse, bounds and expiry\n');
function sample(t,items) {
    consume({accounting:true,partial:false,flows:items,boot:'group-test',seconds:t,dnsAvailable:true,
        names:{'203.0.113.1':{names:['example.test']},'203.0.113.2':{names:['example.test']}}},1700000000+t);
}
function testFlow(client,ip,port) { return [client,ip,port,443,'tcp','usb',8000,300,true]; }
let a=testFlow('192.0.2.2','203.0.113.1',41001), b=testFlow('192.0.2.2','203.0.113.2',41002);
sample(0,[]); sample(4,[a,b]); sample(8,[a,b]); sample(12,[]);
let row=groupList(12)[0];
check(row.count==2 && row.servers==2 && row.rx==16000 && row.tx==600,'group counters or IP list');
let q=values(waiting), observed=filter(q,r=>r.sport==41001);
check(length(observed)==1 && observed[0].rx-observed[0].loggedRx==8000,'duplicate archived connection');
sample(80,[a,testFlow('192.0.2.3','203.0.113.2',41004)]);
check(length(groupList(80))==3,'separate time windows and devices');
check(index(cell('<b>|\n'),'|')<0 && index(cell('<b>'),'&#60;')>=0,'unsafe Markdown');
print('PASS multi-server group, exact totals, repeated samples, device and time isolation, Markdown escapes\n');
