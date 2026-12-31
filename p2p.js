/* 인터넷 P2P 방 (PeerJS / WebRTC). 방 ID를 먼저 잡은 화면이 중계를 맡고, 나가면 남은 사람이 이어받아요. */
function p2pApi(){const ICE=[{urls:'stun:stun.l.google.com:19302'},{urls:['turn:eu-0.turn.peerjs.com:3478','turn:us-0.turn.peerjs.com:3478'],username:'peerjs',credential:'peerjsp'}],
 opt=()=>({debug:1,config:{iceServers:ICE},...window.__PEER||{}});
 return{join:name=>new Promise((done,fail)=>{const id='crabp2p-v4-'+name,mine={},others=new Map(),conns=new Map();let peer,up,hub=false,ok=false,dead=false,first=true,limit;
  const put=(o,d)=>{for(const k of['p','h','s','i','w','o'])if(k in d){if(d[k]===null)delete o[k];else o[k]=d[k];}return o;},
  send=(c,m,fast)=>{if(!c?.open)return;const f=c.fast;try{if(fast&&f?.readyState=='open'&&f.bufferedAmount<65536)f.send(JSON.stringify(m));else c.send(m);}catch(e){console.warn('P2P 전송 실패',e);}},
  all=(m,fast,skip)=>{for(const[k,c]of conns)if(k!==skip)send(c,m,fast);},
  wire=(c,got)=>{c.seen=Date.now();const take=m=>{c.seen=Date.now();if(m&&typeof m=='object')got(m);};c.on('data',take);
   try{const f=c.peerConnection.createDataChannel('fast',{negotiated:true,id:1000,ordered:false,maxRetransmits:0});f.onmessage=e=>{try{take(JSON.parse(e.data));}catch{}};c.fast=f;}catch(e){console.warn('빠른 채널 없음',e);}},
  ready=()=>{clearTimeout(limit);ok=true;if(first){first=false;done(room);}},
  drop=k=>{const c=conns.get(k);if(!c)return;conns.delete(k);others.delete(k);c.close();all({k:'x',id:k});},
  stop=()=>{dead=true;clearTimeout(limit);clearInterval(beat);peer?.destroy();removeEventListener('pagehide',stop);},
  again=()=>{if(dead)return;if(first){stop();return fail(new Error('p2p'));}ok=false;clearTimeout(limit);others.clear();conns.clear();up=null;const old=peer;peer=null;old?.destroy();setTimeout(start,300+Math.random()*900);},
  host=()=>{const me=peer;me.on('connection',c=>{c.on('open',()=>{if(peer!==me||conns.size>=11)return c.close();conns.set(c.peer,c);
     wire(c,m=>{if(m.k!='p'||!m.d||conns.get(c.peer)!==c)return;others.set(c.peer,put({...others.get(c.peer)},m.d));all({k:'p',id:c.peer,d:m.d},m.f,c.peer);});
     send(c,{k:'all',list:[[id,mine],...others]});});c.on('close',()=>{if(peer===me)drop(c.peer);});});
   me.on('disconnected',()=>setTimeout(()=>{if(peer===me&&!me.destroyed&&me.disconnected)me.reconnect();},1000));},
  guest=()=>{const me=peer=new Peer(undefined,opt());me.on('error',()=>{if(peer===me)again();});
   me.on('open',()=>{if(peer!==me||up)return;const c=up=me.connect(id,{reliable:true,serialization:'json'});
    c.on('open',()=>{wire(c,m=>{if(up!==c)return;if(m.k=='all'){others.clear();for(const[k,v]of m.list)if(k!==me.id)others.set(k,v);ready();}
       else if(m.k=='p')others.set(m.id,put({...others.get(m.id)},m.d));else if(m.k=='x')others.delete(m.id);});send(c,{k:'p',d:mine});});
    c.on('close',()=>{if(up===c)again();});});},
  start=()=>{if(dead)return;hub=false;const me=peer=new Peer(id,opt());limit=setTimeout(again,15000);
   me.on('open',()=>{if(peer!==me||hub)return;hub=true;host();ready();});
   me.on('error',e=>{if(peer!==me||hub)return;if(e.type=='unavailable-id'){peer=null;me.destroy();guest();}else again();});},
  beat=setInterval(()=>{const now=Date.now();if(hub){all({k:'hb'});for(const[k,c]of conns)if(now-c.seen>10000)drop(k);}else if(up&&ok){send(up,{k:'hb'});if(now-up.seen>10000)again();}},1000),
  room={hub:()=>hub?null:id,connected:()=>ok&&!dead,peers:()=>[...others].map(([k,v])=>({peer:k,sameTab:false,kind:'viewer',presence:v})),
   presence:async d=>{put(mine,d);const fast=Object.entries(d).every(([k,v])=>'siwo'.includes(k)&&v!==null);
    if(hub)all({k:'p',id,d},fast);else if(ok)send(up,{k:'p',d,f:fast},fast);},
   leave:async()=>stop()};
  addEventListener('pagehide',stop);start();})};}
