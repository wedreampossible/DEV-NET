// Run after the cache functions in dns-names.uc, before the event loop starts.
function check(ok, message) { if (!ok) die(message); }
function answer(name, ttl) {
    cacheAnswer({type:'A', name:name, address:'203.0.113.17', ttl:ttl},100);
}
answer('Example.NET.',30);
check(hint('203.0.113.17',101).names[0]=='example.net','DNS normalization');
answer('static.example.org',4);
check(hint('203.0.113.17',101).shared,'shared IP');
check(!hint('203.0.113.17',105).shared,'short TTL expired');
cacheAnswer({type:'A',name:'example.net',address:'203.0.113.17',ttl:0},106);
check(hint('203.0.113.17',106)==null,'zero TTL withdraws name');
answer('bad/name.example',60);
check(hint('203.0.113.17',106)==null,'invalid domain');
for (let name in ['a.example','b.example','c.example','d.example']) answer(name,900);
check(length(hint('203.0.113.17',101).names)==3 && hint('203.0.113.17',101).shared,'bounded ambiguous names');
check(hint('203.0.113.17',700)==null,'maximum retention');
for(let i=0;i<600;i++) cacheAnswer({type:'A',name:'a.example',address:sprintf('198.51.%d.%d',i>>8,i%256),ttl:10},100);
check(count==max_ips,'bounded IP table');
print('PASS normalization, shared IP, expiration, withdrawal, validation, bounded names and IPs\n');
