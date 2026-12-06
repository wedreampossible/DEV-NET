// Replay the real namespace snapshots through the production map decoder,
// history collector, website grouping and per-server accounting.
let trace=json(fs.readfile(ARGV[0])), expected=trace.kernel;
let mac=join(':',['02','00','00','00','00','02']), ip='198.51.100.2', client='192.0.2.2';
let dns={ [ip]: {names:['download.test'],shared:false} };
let devices={ [client]: {name:'Test laptop',mac} };
function testSample(s, legacy) {
    let raw=map(s.raw,r=>[client,ip,r.sport,8090,'tcp','home',r.rx,r.tx,r.closed]);
    let result={accounting:true,partial:false,boot:legacy?'legacy':'metered',seconds:s.t,
        devices,flows:raw,names:s.t<30?dns:{},dnsAvailable:true};
    if (!legacy) historyFlows(result,s.nft);
    return result;
}
function replay(legacy) {
    for (let s in trace.samples) consume(testSample(s,legacy),1700000000+s.t);
    return groupList(trace.samples[-1].t);
}
let old=replay(true);
if (length(old)==1 && old[0].count==1 && old[0].rx==expected.rx && old[0].tx==expected.tx)
    die('Reset regression was not exercised');
let fixed=replay(false), g=fixed[0];
if (length(fixed)!=1 || length(records)!=1 || g.count!=1 || g.servers!=1 ||
    g.host!='download.test' || g.rx!=expected.rx || g.tx!=expected.tx || records[0].mac!=mac)
    die('Connection identity, site or byte count mismatch');
let ep=groups[g.id].servers[ip];
if(ep.count!=1 || ep.rx!=g.rx || ep.tx!=g.tx) die('Wrong server counters');
let proof=sprintf('%J',{groups:{healthy:true,partial:false,rows:fixed},
    recent:{healthy:true,partial:false,records},servers:{servers:[ep]}});

// Keep a silent direction when its individual map entry expires. A different
// kernel ID on the same tuple is a separate connection within the website row.
function tick(t, items) {
    consume({boot:'unit',accounting:true,seconds:t,devices,names:dns,flows:items},1700000000+t);
}
function conn(id,rx,tx,ended) { return [client,ip,40000,8090,'tcp','home',rx,tx,ended,id]; }
tick(0,[]);
tick(4,[conn(7,10000,300,false)]);
tick(8,[conn(7,11000,null,false)]);
tick(12,[conn(7,15000,700,true)]);
tick(16,[conn(7,15000,700,true),conn(8,3000,200,true)]);
tick(20,[conn(7,15000,700,true),conn(8,3000,200,true)]);
let row=groupList(20)[0];
if (row.count!=2 || row.servers!=1 || row.rx!=18000 || row.tx!=1200)
    die('Directional expiry or reused tuple miscounted');
let last=trace.samples[-1], damaged=json(sprintf('%J',last.nft));
damaged.nftables=filter(damaged.nftables,x=>x.map?.name!='received');
let refused=false;
try { historyFlows({flows:[]},damaged); } catch (_) { refused=true; }
if (!refused) die('Missing map accepted');
let crowded=json(sprintf('%J',last.nft));
for (let x in crowded.nftables) if (x.map) x.map.size=1;
let partialResult={flows:[],accounting:true};
historyFlows(partialResult,crowded);
if (partialResult.accounting || !partialResult.partial) die('Full map presented as complete');
print(proof,'\n');
